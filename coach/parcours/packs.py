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
import os
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from coach.parcours.zone import (
    Bbox,
    Downloader,
    ZoneStore,
    carreaux,
    dlat_km,
    dlon_km,
    elevation_keys,
)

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
            len(bbox) != 4
            or not all(isinstance(t, str) and t for t in textes)
            or not isinstance(info.taille, int)
            or isinstance(info.taille, bool)
            or "/" in info.fichier
            or "\\" in info.fichier
        ):
            raise ValueError("entrée de catalogue invalide")
        return info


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

    pack_id = f"{nom}-{today:%Y-%m}"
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


def merge_catalogue(existing: dict | None, info: PackInfo) -> dict:
    """Catalogue où `info` remplace l'entrée de même nom (les autres sont gardées)."""
    autres = [p for p in parse_catalogue(existing) if p.nom != info.nom]
    return {
        "version": CATALOGUE_VERSION,
        "attribution": ATTRIBUTION,
        "packs": [p.to_json() for p in autres] + [info.to_json()],
    }


def fetch_catalogue(repo: str | None = None) -> dict | None:
    """Catalogue publié, ou None s'il n'existe pas encore ou si GitHub ne répond pas."""
    import httpx

    try:
        r = httpx.get(pack_url(CATALOGUE_FILE, repo), follow_redirects=True, timeout=30)
        if r.status_code != 200:
            return None
        doc = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None
