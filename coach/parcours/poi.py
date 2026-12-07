"""Points d'intérêt OSM : catégories, règles de rétention, poids et libellés."""

import re
from dataclasses import dataclass
from typing import Literal

PoiCategory = Literal[
    "viewpoint", "peak", "waterfall", "cave", "castle", "ruins", "monument",
    "lighthouse", "tower", "attraction", "worship", "artwork", "memorial", "tree",
    "garden", "bridge",
]  # fmt: skip

# Libellé et poids (intérêt relatif) de chaque catégorie.
CATEGORIES: dict[PoiCategory, tuple[str, float]] = {
    "viewpoint": ("Belvédère", 1.0),
    "peak": ("Sommet", 0.9),
    "waterfall": ("Cascade", 1.0),
    "cave": ("Grotte", 0.7),
    "castle": ("Château", 1.0),
    "ruins": ("Ruines", 0.8),
    "monument": ("Monument", 0.7),
    "lighthouse": ("Phare", 0.9),
    "tower": ("Tour d'observation", 0.8),
    "attraction": ("Curiosité", 0.7),
    "worship": ("Édifice religieux", 0.5),
    "artwork": ("Œuvre d'art", 0.4),
    "memorial": ("Mémorial", 0.4),
    "tree": ("Arbre remarquable", 0.5),
    "garden": ("Jardin", 0.5),
    "bridge": ("Pont", 0.5),
}
# Supplément de poids d'un point d'intérêt notable (wikidata, wikipedia ou heritage).
NOTABLE_BONUS = 0.3

_NOTABLE_KEYS = ("wikidata", "wikipedia", "heritage")
# Caractères de contrôle interdits en XML 1.0 (tabulation et fins de ligne admises) : un
# nom qui en contient rendrait le GPX illisible.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_WORSHIP_BUILDINGS = {"church", "chapel", "cathedral"}


@dataclass(frozen=True, slots=True)
class Poi:
    osm_id: str  # "n123", "w456", "r789"
    category: PoiCategory
    name: str | None
    lat: float
    lon: float
    notable: bool  # wikidata, wikipedia ou heritage
    area: bool  # centre d'un way ou d'une relation


@dataclass(frozen=True, slots=True)
class PoiSeen:
    """Point d'intérêt vu sur une boucle."""

    poi: Poi
    km: float
    objective: bool


def is_notable(tags: dict[str, str]) -> bool:
    return any(tags.get(k) for k in _NOTABLE_KEYS)


def poi_category(tags: dict[str, str]) -> PoiCategory | None:
    """Catégorie d'un élément s'il mérite d'être retenu, sinon None."""
    named = bool(tags.get("name"))
    notable = is_notable(tags)
    if tags.get("tourism") == "viewpoint":
        return "viewpoint"
    if tags.get("natural") == "waterfall":
        return "waterfall"
    if tags.get("man_made") == "lighthouse":
        return "lighthouse"
    if tags.get("man_made") == "tower" and tags.get("tower:type") == "observation":
        return "tower"
    if tags.get("natural") == "peak" and named:
        return "peak"
    if tags.get("natural") == "cave_entrance" and named:
        return "cave"
    if tags.get("historic") in ("castle", "fort", "manor") and named:
        return "castle"
    if tags.get("historic") in ("ruins", "archaeological_site") and named:
        return "ruins"
    if tags.get("historic") == "monument" and named:
        return "monument"
    if tags.get("tourism") == "attraction" and named:
        return "attraction"
    if (
        tags.get("amenity") == "place_of_worship"
        or tags.get("building") in _WORSHIP_BUILDINGS
    ) and notable:
        return "worship"
    if tags.get("tourism") == "artwork" and notable:
        return "artwork"
    if tags.get("historic") == "memorial" and notable:
        return "memorial"
    if tags.get("natural") == "tree" and (
        notable or tags.get("denotation") == "natural_monument"
    ):
        return "tree"
    if tags.get("leisure") == "garden" and notable:
        return "garden"
    if tags.get("man_made") == "bridge" and notable:
        return "bridge"
    return None


def poi_from_element(el: dict) -> Poi | None:
    """Point d'intérêt d'un élément Overpass : nœud (lat/lon) ou way/relation (center).

    Le nom est débarrassé des caractères de contrôle interdits en XML ; vide ensuite, il
    ne compte pas (ni pour le nom, ni pour les catégories qui en exigent un)."""
    tags = el.get("tags") or {}
    if tags.get("name"):
        tags = {**tags, "name": _CONTROL.sub("", tags["name"])}
    category = poi_category(tags)
    kind = el.get("type")
    if category is None or kind not in ("node", "way", "relation") or "id" not in el:
        return None
    area = kind != "node"
    pos = el.get("center") if area else el
    if not pos or pos.get("lat") is None or pos.get("lon") is None:
        return None
    return Poi(
        f"{kind[0]}{el['id']}",
        category,
        tags.get("name") or None,
        float(pos["lat"]),
        float(pos["lon"]),
        is_notable(tags),
        area,
    )


def label(p: Poi) -> str:
    """Nom du point d'intérêt, sinon libellé de sa catégorie."""
    return p.name or CATEGORIES[p.category][0]


def weight(p: Poi) -> float:
    """Poids de la catégorie, majoré si le point est notable."""
    return CATEGORIES[p.category][1] + (NOTABLE_BONUS if p.notable else 0.0)
