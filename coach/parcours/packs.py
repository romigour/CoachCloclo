"""Packs de cartes : extraits du cache de zone publiés dans la release GitHub `cartes`.

Un pack est un zip au format du cache (`osm/<i>_<j>.json.gz`,
`elevation/13/<x>/<y>.png` ou `.none`) accompagné d'un `manifest.json`. Les carreaux
OSM d'un pack portent `"pack": "<id>"` : ils ne périment jamais. La release (tag
`cartes`, marquée pre-release pour ne jamais devenir la « latest » lue par l'updater)
contient aussi `catalogue.json`, la liste des packs disponibles.
"""

import gzip
import hashlib
import json
import logging
import math
import os
import re
import tempfile
import urllib.parse
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from coach.files import write_atomic
from coach.parcours.models import JobCancelled, ParcoursError
from coach.parcours.zone import (
    Bbox,
    Downloader,
    ZoneStore,
    _Tenu,
    _verrou,
    carreaux,
    dlat_km,
    dlon_km,
    elevation_keys,
)
from coach.version import app_version

ATTRIBUTION = "© contributeurs OpenStreetMap (ODbL), altitude Tilezen/Mapzen Terrarium"
PACK_RELEASE_TAG = "cartes"
DEFAULT_REPO = "romigour/CoachCloclo"
CATALOGUE_FILE = "catalogue.json"
CATALOGUE_VERSION = 1
MANIFEST_FILE = "manifest.json"


def pack_repo() -> str:
    """Dépôt GitHub des packs : `COACH_UPDATE_REPO` (comme l'updater) ou le dépôt officiel."""
    return os.environ.get("COACH_UPDATE_REPO") or DEFAULT_REPO


def pack_url(fichier: str, repo: str | None = None) -> str:
    return f"https://github.com/{repo or pack_repo()}/releases/download/{PACK_RELEASE_TAG}/{fichier}"


@dataclass(frozen=True)
class PackInfo:
    id: str
    nom: str
    bbox: Bbox
    fichier: str
    taille: int
    sha256: str
    cree_le: str

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "nom": self.nom,
            "bbox": list(self.bbox),
            "fichier": self.fichier,
            "taille": self.taille,
            "sha256": self.sha256,
            "cree_le": self.cree_le,
        }

    @classmethod
    def from_json(cls, d: dict) -> "PackInfo":
        try:
            bbox = tuple(float(v) for v in d["bbox"])
            info = cls(
                id=d["id"],
                nom=d["nom"],
                bbox=bbox,  # type: ignore[arg-type]
                fichier=d["fichier"],
                taille=d["taille"],
                sha256=d["sha256"],
                cree_le=d["cree_le"],
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"entrée de catalogue invalide : {e}") from e
        textes = (info.id, info.nom, info.fichier, info.sha256, info.cree_le)
        if (
            not all(isinstance(t, str) and t for t in textes)
            or not _NOM_FICHIER.fullmatch(info.id)
            or not _NOM_FICHIER.fullmatch(info.fichier)
            or not isinstance(info.taille, int)
            or isinstance(info.taille, bool)
            or not _bbox_ok(bbox)
        ):
            raise ValueError("entrée de catalogue invalide")
        return info


# id et fichier servent de noms de fichier : ni séparateur, ni « .. ».
_NOM_FICHIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(\.zip)?")
# Un pack couvre une ville et ses environs : au plus 2° de côté.
_PACK_MAX_DEG = 2.0


def _bbox_ok(bbox: tuple) -> bool:
    if len(bbox) != 4 or not all(math.isfinite(v) for v in bbox):
        return False
    s, w, n, e = bbox
    return (
        -90 <= s < n <= 90
        and -180 <= w < e <= 180
        and n - s <= _PACK_MAX_DEG
        and e - w <= _PACK_MAX_DEG
    )


def parse_catalogue(doc: object) -> list[PackInfo]:
    """Packs d'un catalogue ; une version inconnue ou une entrée invalide est ignorée."""
    if not isinstance(doc, dict) or doc.get("version") != CATALOGUE_VERSION:
        return []
    packs = []
    for d in doc.get("packs") or []:
        try:
            packs.append(PackInfo.from_json(d))
        except ValueError:
            continue
    return packs


def pack_bbox(lat: float, lon: float, rayon_km: float) -> Bbox:
    """Carré de côté 2 × rayon centré sur (lat, lon)."""
    dlat, dlon = dlat_km(rayon_km), dlon_km(rayon_km, lat)
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def display_name(nom: str) -> str:
    return nom[:1].upper() + nom[1:]


def pack_members(root: Path, bbox: Bbox) -> list[str]:
    """Chemins (relatifs au cache `root`) qu'un pack de cette emprise contient,
    hors manifeste. Lève FileNotFoundError si le cache est incomplet."""
    root = Path(root)
    out = [f"osm/{i}_{j}.json.gz" for i, j in carreaux(bbox)]
    for rel in out:
        if not (root / rel).is_file():
            raise FileNotFoundError(rel)
    for x, y in elevation_keys(bbox):
        base = f"elevation/13/{x}/{y}"
        if (root / f"{base}.png").is_file():
            out.append(f"{base}.png")
        elif (root / f"{base}.none").is_file():
            out.append(f"{base}.none")
        else:
            raise FileNotFoundError(f"{base}.png")
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def build_pack(
    nom: str,
    lat: float,
    lon: float,
    rayon_km: float,
    travail: Path,
    sortie: Path,
    downloader: Downloader,
    today: date,
    progress: Callable[[str], None] | None = None,
) -> PackInfo:
    """Télécharge la zone dans le cache de travail `travail` (reprise automatique :
    ce qui y est déjà n'est pas retéléchargé) puis écrit `<sortie>/<id>.zip`."""
    travail, sortie = Path(travail), Path(sortie)
    bbox = pack_bbox(lat, lon, rayon_km)
    ZoneStore(travail, downloader).load(bbox, progress=progress)

    pack_id = f"{nom}-{today:%Y-%m-%d}"
    fichier = f"{pack_id}.zip"
    membres = pack_members(travail, bbox)
    manifest = {
        "id": pack_id,
        "nom": display_name(nom),
        "bbox": list(bbox),
        "cree_le": today.isoformat(),
        "attribution": ATTRIBUTION,
        "fichiers": membres,
    }
    sortie.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=sortie, prefix=".tmp-", suffix=".zip")
    os.close(fd)
    try:
        # Fichiers déjà compressés (gzip, PNG) : stockés tels quels.
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as z:
            z.writestr(MANIFEST_FILE, json.dumps(manifest, ensure_ascii=False, indent=1))
            for rel in membres:
                src = travail / rel
                if rel.startswith("osm/"):
                    with gzip.open(src, "rt", encoding="utf-8") as f:
                        doc = json.load(f)
                    doc["pack"] = pack_id
                    data = gzip.compress(
                        json.dumps(doc, separators=(",", ":")).encode("utf-8")
                    )
                    z.writestr(rel, data)
                else:
                    z.write(src, rel)
        dest = sortie / fichier
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return PackInfo(
        id=pack_id,
        nom=display_name(nom),
        bbox=bbox,
        fichier=fichier,
        taille=dest.stat().st_size,
        sha256=_sha256(dest),
        cree_le=today.isoformat(),
    )


def spec_toml(nom: str, lat: float, lon: float, rayon_km: float) -> str:
    """Fichier `cartes/packs/<nom>.toml` qui décrit un pack (centre à 4 décimales)."""
    rayon = int(rayon_km) if float(rayon_km).is_integer() else rayon_km
    return f'nom = "{nom}"\ncentre = [{round(lat, 4)}, {round(lon, 4)}]\nrayon_km = {rayon}\n'


def proposal_url(
    nom: str, lat: float, lon: float, rayon_km: float, nom_affiche: str, repo: str
) -> str:
    """Page GitHub de création de `cartes/packs/<nom>.toml` (copie du dépôt et PR
    proposées par GitHub à un non-contributeur)."""
    query = urllib.parse.urlencode({
        "filename": f"cartes/packs/{nom}.toml",
        "value": spec_toml(nom, lat, lon, rayon_km),
        "message": f"Pack de cartes : {nom_affiche}",
    })
    return f"https://github.com/{repo}/new/master?{query}"


def merge_catalogue(existing: dict | None, info: PackInfo) -> dict:
    """Catalogue où `info` remplace l'entrée de même nom (les autres sont gardées)."""
    autres = [p for p in parse_catalogue(existing) if p.nom != info.nom]
    return {
        "version": CATALOGUE_VERSION,
        "attribution": ATTRIBUTION,
        "packs": [p.to_json() for p in autres] + [info.to_json()],
    }


def replaced_file(existing: dict | None, info: PackInfo) -> str | None:
    """Fichier de l'entrée de même nom du catalogue publié, s'il diffère de celui de
    `info` : le zip que la republication remplace et qu'il faut retirer de la release."""
    for p in parse_catalogue(existing):
        if p.nom == info.nom and p.fichier != info.fichier:
            return p.fichier
    return None


def fetch_catalogue(repo: str | None = None, strict: bool = False) -> dict | None:
    """Catalogue publié, ou None s'il n'existe pas encore ou si GitHub ne répond pas.

    `strict` (publication) : seul un 404 donne None ; tout autre échec (HTTP, délai,
    JSON) lève RuntimeError, pour ne jamais republier un catalogue amputé."""
    import httpx

    try:
        r = httpx.get(pack_url(CATALOGUE_FILE, repo), follow_redirects=True, timeout=30)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        doc = r.json()
        if not isinstance(doc, dict):
            raise ValueError("document JSON inattendu")
    except (httpx.HTTPError, ValueError) as e:
        if strict:
            raise RuntimeError(f"Catalogue publié illisible : {e}") from e
        return None
    return doc


# --- Côté application : catalogue, téléchargement et installation ---------------

_log = logging.getLogger(__name__)

CATALOGUE_MAX_AGE = timedelta(hours=24)
_CHUNK = 64 * 1024
# Seuls chemins admis dans un pack (jamais de « .. », de chemin absolu ni d'autre fichier).
_MEMBRE = re.compile(r"(manifest\.json|osm/-?\d+_-?\d+\.json\.gz|elevation/13/\d+/\d+\.(png|none))")


class PackSource(Protocol):
    def catalogue(self) -> bytes | None:
        """Contenu de catalogue.json, ou None s'il n'est pas publié (404)."""
        ...

    def download(
        self,
        fichier: str,
        dest: Path,
        on_bytes: Callable[[int, int], None],
        cancelled: Callable[[], bool],
    ) -> None:
        """Écrit le fichier dans `dest` ; `on_bytes(reçus, total)` ; JobCancelled si
        `cancelled()` devient vrai ; OSError ou httpx.HTTPError en cas d'échec."""
        ...


class HttpPackSource:
    """Fichiers de la release `cartes` du dépôt `repo` (URL directes, sans l'API)."""

    def __init__(self, repo: str, transport=None):
        import httpx

        self.repo = repo
        self._client = httpx.Client(
            transport=transport,
            headers={"User-Agent": f"CoachCloclo/{app_version()}"},
            follow_redirects=True,
            timeout=30,
        )

    def close(self) -> None:
        self._client.close()

    def catalogue(self) -> bytes | None:
        # Délai court : ce petit fichier ne doit jamais retarder longtemps Overpass.
        r = self._client.get(pack_url(CATALOGUE_FILE, self.repo), timeout=10)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.content

    def download(self, fichier, dest, on_bytes, cancelled) -> None:
        with self._client.stream("GET", pack_url(fichier, self.repo)) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            recus = 0
            with open(dest, "wb") as f:
                for bloc in r.iter_bytes(_CHUNK):
                    if cancelled():
                        raise JobCancelled()
                    f.write(bloc)
                    recus += len(bloc)
                    on_bytes(recus, total)


def _mo(recus: int, total: int) -> tuple[int, int]:
    """(reçus, total) en Mo arrondis ; le dernier message montre toujours le total."""
    total_mo = max(1, round(total / 1e6))
    return (total_mo if recus >= total else min(round(recus / 1e6), total_mo)), total_mo


class Packs:
    """Installe à la demande, dans le cache `root`, les packs du catalogue publié."""

    def __init__(
        self,
        root: Path,
        source: PackSource,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.root = Path(root)
        self.source = source
        self._now = now

    @property
    def _dir(self) -> Path:
        return self.root / "packs"

    def close(self) -> None:
        close = getattr(self.source, "close", None)
        if close is not None:
            close()

    # -- catalogue --

    def _local_catalogue(self) -> tuple[object, datetime] | None:
        try:
            doc = json.loads((self._dir / CATALOGUE_FILE).read_text(encoding="utf-8"))
            return doc["catalogue"], datetime.fromisoformat(doc["fetched_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def catalogue_fetched_at(self) -> datetime | None:
        """Date de la copie locale du catalogue, ou None s'il n'y en a pas."""
        local = self._local_catalogue()
        return None if local is None else local[1]

    def catalogue(self, force: bool = False) -> list[PackInfo]:
        """Packs publiés : copie locale de moins de 24 h, sinon relue sur GitHub ; si
        GitHub ne répond pas, la copie locale (même ancienne) ; sinon aucun.
        `force` ignore la fraîcheur de la copie locale."""
        local = self._local_catalogue()
        if not force and local is not None and self._now() - local[1] <= CATALOGUE_MAX_AGE:
            return parse_catalogue(local[0])
        try:
            raw = self.source.catalogue()
            doc = None if raw is None else json.loads(raw)
        except Exception as e:  # réseau, HTTP, JSON : on se rabat sur la copie locale
            _log.warning("Catalogue des packs indisponible : %s", e)
            return parse_catalogue(local[0]) if local is not None else []
        if doc is None:
            return []
        write_atomic(
            self._dir / CATALOGUE_FILE,
            json.dumps({"fetched_at": self._now().isoformat(), "catalogue": doc}).encode("utf-8"),
        )
        return parse_catalogue(doc)

    # -- installation --

    def installed(self) -> set[str]:
        try:
            ids = json.loads((self._dir / "installes.json").read_text(encoding="utf-8"))
            return {i for i in ids if isinstance(i, str)}
        except (OSError, ValueError, TypeError):
            return set()

    def refused(self) -> set[str]:
        """Noms des packs refusés : ensure_for ne les installe plus."""
        try:
            noms = json.loads((self._dir / "refuses.json").read_text(encoding="utf-8"))
            return {n for n in noms if isinstance(n, str)}
        except (OSError, ValueError, TypeError):
            return set()

    def _fiche_path(self, pack_id: str) -> Path:
        return self._dir / "fiches" / f"{pack_id}.json"

    def fiches(self) -> dict[str, PackInfo]:
        """Packs installés connus, par id : fiche locale, sinon entrée du catalogue
        local. Un pack installé sans fiche ni entrée de catalogue est absent."""
        local = self._local_catalogue()
        du_catalogue = {p.id: p for p in parse_catalogue(local[0])} if local else {}
        out: dict[str, PackInfo] = {}
        for pack_id in self.installed():
            try:
                doc = json.loads(self._fiche_path(pack_id).read_text(encoding="utf-8"))
                out[pack_id] = PackInfo.from_json(doc)
                continue
            except (OSError, ValueError, TypeError):
                pass
            if pack_id in du_catalogue:
                out[pack_id] = du_catalogue[pack_id]
        return out

    def _update_registry(self, ajoute: str | None = None, retire: str | None = None) -> None:
        registre = self._dir / "installes.json"
        # Verrou commun : deux packs installés en même temps ne s'effacent pas.
        with _Tenu(_verrou(registre), lambda: False):
            ids = self.installed() - ({retire} if retire else set())
            if ajoute:
                ids.add(ajoute)
            write_atomic(registre, json.dumps(sorted(ids)).encode("utf-8"))

    def _update_refused(self, ajoute: str | None = None, retire: str | None = None) -> None:
        fichier = self._dir / "refuses.json"
        with _Tenu(_verrou(fichier), lambda: False):
            noms = self.refused() - ({retire} if retire else set())
            if ajoute:
                noms.add(ajoute)
            if noms == self.refused():
                return
            write_atomic(fichier, json.dumps(sorted(noms), ensure_ascii=False).encode("utf-8"))

    def install(
        self,
        info: PackInfo,
        progress: Callable[[str], None] | None,
        cancelled: Callable[[], bool],
    ) -> None:
        """Installation explicite : télécharge et installe `info`, même s'il avait
        été refusé. Lève l'erreur d'échec (JobCancelled, OSError, ValueError…)."""
        with _Tenu(_verrou(self._dir / info.id), cancelled):
            self._install(info, progress, cancelled)

    def remove(self, pack_id: str, refuser: bool = False) -> None:
        """Supprime un pack installé : ses carreaux OSM (marqués de son id) et les
        tuiles d'altitude que nul autre pack installé ne couvre. `refuser` empêche
        ensure_for de le réinstaller. ParcoursError si le pack n'est pas installé."""
        with _Tenu(_verrou(self._dir / pack_id), lambda: False):
            if pack_id not in self.installed():
                raise ParcoursError(f"Le pack « {pack_id} » n'est pas installé.")
            fiches = self.fiches()
            info = fiches.get(pack_id)
            if info is not None:
                self._remove_files(info, [i for k, i in fiches.items() if k != pack_id])
            self._fiche_path(pack_id).unlink(missing_ok=True)
            self._update_registry(retire=pack_id)
            if refuser and info is not None:
                self._update_refused(ajoute=info.nom)

    def drop_older(self, info: PackInfo) -> list[str]:
        """Retire (sans refus) les autres packs installés de même nom que `info` :
        une seule version d'un lieu reste installée. Renvoie les ids retirés."""
        partis = []
        for old_id, old in self.fiches().items():
            if old_id != info.id and old.nom == info.nom:
                self.remove(old_id)
                partis.append(old_id)
        return partis

    def _remove_files(self, info: PackInfo, autres: list[PackInfo]) -> None:
        # Ce qu'un autre pack installé couvre reste : un carreau commun porte l'id
        # de `info` quand `info` a été installé en dernier.
        osm_gardes: set[tuple[int, int]] = set()
        gardees: set[tuple[int, int]] = set()
        for autre in autres:
            try:
                osm_gardes.update(carreaux(autre.bbox))
                gardees.update(elevation_keys(autre.bbox))
            except (ValueError, OverflowError):
                continue
        for i, j in set(carreaux(info.bbox)) - osm_gardes:
            f = self.root / f"osm/{i}_{j}.json.gz"
            try:
                with gzip.open(f, "rt", encoding="utf-8") as fh:
                    doc = json.load(fh)
                ok = isinstance(doc, dict) and doc.get("pack") == info.id
            except (OSError, ValueError, EOFError):
                continue  # absent ou illisible : laissé tel quel
            if ok:
                with _Tenu(_verrou(f), lambda: False):
                    f.unlink(missing_ok=True)
        for x, y in set(elevation_keys(info.bbox)) - gardees:
            for ext in ("png", "none"):
                f = self.root / f"elevation/13/{x}/{y}.{ext}"
                with _Tenu(_verrou(f), lambda: False):
                    f.unlink(missing_ok=True)

    def ensure_for(
        self,
        tiles: list[tuple[int, int]],
        progress: Callable[[str], None] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
        force_catalogue: bool = False,
    ) -> bool:
        """Installe chaque pack non installé qui couvre au moins un des carreaux OSM
        `tiles`. Vrai si un pack a été installé. Ne lève que JobCancelled : un échec
        (GitHub, pack corrompu) est journalisé et le pack sera retenté plus tard.
        `force_catalogue` relit le catalogue sur GitHub sans attendre ses 24 h."""
        try:
            catalogue = self.catalogue(force=force_catalogue)
        except Exception as e:
            _log.warning("Catalogue des packs illisible : %s", e)
            return False
        voulus = set(tiles)
        refuses = self.refused()
        installe = False
        for info in catalogue:
            if info.nom in refuses:
                continue
            try:
                if not voulus & set(carreaux(info.bbox)):
                    continue
            except (ValueError, OverflowError) as e:  # filet : bbox déjà validée
                _log.warning("Pack %s ignoré : %s", info.id, e)
                continue
            # Deux générations simultanées : la seconde attend puis voit le pack installé.
            with _Tenu(_verrou(self._dir / info.id), cancelled):
                if info.id in self.installed():
                    continue
                try:
                    self._install(info, progress, cancelled)
                    installe = True
                    self.drop_older(info)
                except JobCancelled:
                    raise
                except Exception as e:
                    _log.warning("Pack %s non installé : %s", info.id, e)
        return installe

    def _install(
        self,
        info: PackInfo,
        progress: Callable[[str], None] | None,
        cancelled: Callable[[], bool],
    ) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._dir / f".tmp-{info.id}.zip"
        dernier: list[tuple[int, int] | None] = [None]

        def on_bytes(recus: int, total: int) -> None:
            mo = _mo(recus, total or info.taille)
            if progress is not None and mo != dernier[0]:
                dernier[0] = mo
                progress(f"Téléchargement des cartes de {info.nom} ({mo[0]} / {mo[1]} Mo)")

        try:
            on_bytes(0, info.taille)
            self.source.download(info.fichier, tmp, on_bytes, cancelled)
            self._install_zip_locked(info, tmp, cancelled)
        finally:
            tmp.unlink(missing_ok=True)

    def install_zip(
        self,
        info: PackInfo,
        zip_path: Path,
        cancelled: Callable[[], bool],
    ) -> None:
        """Installe le zip déjà présent `zip_path` (taille et SHA-256 vérifiées comme
        pour un téléchargement) ; le fichier n'est pas supprimé."""
        with _Tenu(_verrou(self._dir / info.id), cancelled):
            self._install_zip_locked(info, Path(zip_path), cancelled)

    def _install_zip_locked(
        self, info: PackInfo, tmp: Path, cancelled: Callable[[], bool]
    ) -> None:
        """Corps de l'installation ; l'appelant tient le verrou de `info.id`."""
        self._dir.mkdir(parents=True, exist_ok=True)
        if tmp.stat().st_size != info.taille or _sha256(tmp) != info.sha256:
            raise ValueError("taille ou empreinte SHA-256 inattendue")
        with zipfile.ZipFile(tmp) as z:
            noms = z.namelist()
            refuses = [n for n in noms if not _MEMBRE.fullmatch(n)]
            if refuses:
                raise ValueError(f"chemins refusés dans le pack : {refuses[:3]}")
            for n in noms:
                if n == MANIFEST_FILE:
                    continue
                if cancelled():
                    raise JobCancelled()
                dest = self.root / n
                data = z.read(n)
                with _Tenu(_verrou(dest), cancelled):
                    write_atomic(dest, data)
        write_atomic(
            self._fiche_path(info.id),
            json.dumps(info.to_json(), ensure_ascii=False).encode("utf-8"),
        )
        self._update_registry(ajoute=info.id)
        self._update_refused(retire=info.nom)
