"""Fichiers `cartes/packs/<nom>.toml` : déclaration d'un pack de cartes et validation."""

import math
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from coach.parcours.packs import PackInfo, _bbox_ok, display_name, pack_bbox

NOM_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")
RAYON_MAX_KM = 50.0
_CLES = {"nom", "centre", "rayon_km"}


@dataclass(frozen=True)
class PackSpec:
    nom: str
    lat: float
    lon: float
    rayon_km: float


def _nombre(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def load_spec(path: Path) -> PackSpec:
    """Lit un fichier de pack ; lève ValueError (message en français) s'il est invalide."""
    try:
        doc = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"fichier illisible : {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"TOML invalide : {e}") from e
    manquantes = _CLES - doc.keys()
    if manquantes:
        raise ValueError("clé manquante : " + ", ".join(sorted(manquantes)))
    en_trop = doc.keys() - _CLES
    if en_trop:
        raise ValueError("clé inconnue : " + ", ".join(sorted(en_trop)))
    nom, centre, rayon = doc["nom"], doc["centre"], doc["rayon_km"]
    if not isinstance(nom, str) or not NOM_RE.fullmatch(nom):
        raise ValueError(
            "nom invalide : 2 à 40 caractères, minuscules sans accent, chiffres et tirets "
            "(commence par une lettre ou un chiffre)"
        )
    if not (isinstance(centre, list) and len(centre) == 2 and all(_nombre(v) for v in centre)):
        raise ValueError("centre invalide : deux nombres attendus, [latitude, longitude]")
    if not _nombre(rayon) or not 0 < rayon <= RAYON_MAX_KM:
        raise ValueError(f"rayon_km invalide : un nombre entre 0 (exclu) et {RAYON_MAX_KM:g}")
    lat, lon = float(centre[0]), float(centre[1])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("centre invalide : latitude ou longitude hors limites")
    return PackSpec(nom, lat, lon, rayon)


def check_spec(spec: PackSpec, fichier: Path, catalogue: list[PackInfo]) -> list[str]:
    """Problèmes d'un pack proposé (liste vide si OK)."""
    problemes = []
    if Path(fichier).stem != spec.nom:
        problemes.append(f"le nom « {spec.nom} » doit être celui du fichier ({Path(fichier).stem}.toml)")
    bbox = pack_bbox(spec.lat, spec.lon, spec.rayon_km)
    if not _bbox_ok(bbox):
        problemes.append("l'emprise du pack est invalide ou dépasse 2° de côté")
        return problemes
    s, w, n, e = bbox
    nom_affiche = display_name(spec.nom)
    for info in catalogue:
        if info.nom == nom_affiche:
            continue  # mise à jour du même pack
        s2, w2, n2, e2 = info.bbox
        if s < n2 and s2 < n and w < e2 and w2 < e:
            problemes.append(f"l'emprise chevauche le pack existant « {info.nom} »")
    return problemes
