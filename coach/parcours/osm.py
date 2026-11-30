"""OSM : requête Overpass, classification des voies, profils de coût, forêts."""

from dataclasses import dataclass
from typing import Literal

CostClass = Literal[
    "car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"
]

# Multiplicateurs de coût par classe (spec 6.2). Ordre : car_free, quasi_car_free,
# small_road, road, major_road, steps.
PROFILES: dict[Literal["car_free", "soft"], dict[CostClass, float]] = {
    "car_free": {
        "car_free": 1.0,
        "quasi_car_free": 1.3,
        "small_road": 2.5,
        "road": 5,
        "major_road": 12,
        "steps": 1.5,
    },
    "soft": {
        "car_free": 1.0,
        "quasi_car_free": 1.1,
        "small_road": 1.3,
        "road": 2,
        "major_road": 4,
        "steps": 1.5,
    },
}

_EXCLUS = {
    "motorway", "trunk", "motorway_link", "trunk_link", "construction",
    "proposed", "raceway", "bus_guideway", "abandoned", "disused",
}
_CAR_FREE = {"path", "footway", "bridleway", "track", "pedestrian", "cycleway"}
_SMALL = {"residential", "unclassified"}
_ROAD = {"tertiary", "tertiary_link"}
_MAJOR = {"secondary", "secondary_link", "primary", "primary_link"}
_FOOT_OK = {"yes", "designated", "permissive"}


def classify(tags: dict[str, str]) -> CostClass | None:
    """Classe de coût d'une voie, ou None si elle doit être exclue du graphe."""
    hw = tags.get("highway")
    if hw is None or hw in _EXCLUS:
        return None
    if tags.get("area") == "yes":
        return None
    if "abandoned:highway" in tags or "disused:highway" in tags:
        return None
    foot = tags.get("foot")
    if foot in ("no", "private"):
        return None
    acces_ferme = tags.get("access") in ("private", "no")
    if acces_ferme and foot not in _FOOT_OK:
        return None
    if hw == "steps":
        return "steps"
    connu = (
        hw in _CAR_FREE or hw in _SMALL or hw in _ROAD or hw in _MAJOR
        or hw in ("service", "living_street")
    )
    if not connu:
        return None
    # Accès réservé aux piétons ou interdit aux véhicules motorisés.
    if tags.get("motor_vehicle") == "no" or acces_ferme:
        return "car_free"
    if hw == "service":
        if tags.get("service") in ("driveway", "parking_aisle"):
            return "small_road"
        return "quasi_car_free"
    if hw == "living_street":
        return "quasi_car_free"
    if hw == "track" and tags.get("tracktype") == "grade1":
        return "quasi_car_free"
    if hw in _CAR_FREE:
        return "car_free"
    if hw in _SMALL:
        return "small_road"
    if hw in _ROAD:
        return "road"
    return "major_road"


def overpass_query(south: float, west: float, north: float, east: float) -> str:
    """Requête Overpass : voies `highway` (ids de nœuds + géométrie) et forêts."""
    bbox = f"{south},{west},{north},{east}"
    return (
        "[out:json][timeout:90];("
        f'way["highway"]({bbox});'
        f'way["landuse"="forest"]({bbox});'
        f'way["natural"="wood"]({bbox});'
        f'relation["landuse"="forest"]({bbox});'
        f'relation["natural"="wood"]({bbox});'
        ");out body geom;"
    )


@dataclass
class OsmWay:
    id: int
    nodes: list[int]
    coords: list[tuple[float, float]]
    tags: dict[str, str]


@dataclass
class OsmData:
    ways: list[OsmWay]
    forests: list[list[tuple[float, float]]]  # anneaux extérieurs (lat, lon)


def _coords(geometry: list[dict]) -> list[tuple[float, float]]:
    return [(p["lat"], p["lon"]) for p in geometry]


def _est_foret(tags: dict[str, str]) -> bool:
    return tags.get("landuse") == "forest" or tags.get("natural") == "wood"


def _joindre_anneaux(
    segments: list[list[tuple[float, float]]],
) -> list[list[tuple[float, float]]]:
    """Assemble des segments bout à bout en anneaux fermés ; les autres sont ignorés."""
    restants = [s for s in segments if len(s) >= 2]
    anneaux = []
    while restants:
        anneau = list(restants.pop(0))
        while anneau[0] != anneau[-1]:
            for i, s in enumerate(restants):
                if s[0] == anneau[-1]:
                    anneau.extend(s[1:])
                elif s[-1] == anneau[-1]:
                    anneau.extend(reversed(s[:-1]))
                elif s[-1] == anneau[0]:
                    anneau = s[:-1] + anneau
                elif s[0] == anneau[0]:
                    anneau = list(reversed(s[1:])) + anneau
                else:
                    continue
                restants.pop(i)
                break
            else:
                break  # plus de segment raccordable
        if anneau[0] == anneau[-1] and len(anneau) >= 4:
            anneaux.append(anneau)
    return anneaux


def parse_overpass(payload: dict) -> OsmData:
    """Extrait les voies praticables et les anneaux de forêt d'une réponse Overpass."""
    ways: list[OsmWay] = []
    forests: list[list[tuple[float, float]]] = []
    for el in payload.get("elements", []):
        tags = el.get("tags") or {}
        if el.get("type") == "way":
            coords = _coords(el.get("geometry") or [])
            if "highway" in tags:
                if classify(tags) is not None and len(coords) >= 2:
                    ways.append(OsmWay(el["id"], list(el.get("nodes", [])), coords, tags))
            elif _est_foret(tags) and len(coords) >= 4 and coords[0] == coords[-1]:
                forests.append(coords)
        elif el.get("type") == "relation" and _est_foret(tags):
            segments = [
                _coords(m["geometry"])
                for m in el.get("members", [])
                if m.get("role") == "outer" and m.get("geometry")
            ]
            forests.extend(_joindre_anneaux(segments))
    return OsmData(ways, forests)


class ForestIndex:
    """Test d'appartenance à une forêt (rayon pair-impair, préfiltre par boîte)."""

    def __init__(self, polygons: list[list[tuple[float, float]]]):
        self._polys = []
        for poly in polygons:
            if len(poly) < 3:
                continue
            lats = [p[0] for p in poly]
            lons = [p[1] for p in poly]
            self._polys.append((min(lats), max(lats), min(lons), max(lons), poly))

    def contains(self, lat: float, lon: float) -> bool:
        for lat0, lat1, lon0, lon1, poly in self._polys:
            if lat < lat0 or lat > lat1 or lon < lon0 or lon > lon1:
                continue
            if self._dans(lat, lon, poly):
                return True
        return False

    @staticmethod
    def _dans(lat: float, lon: float, poly: list[tuple[float, float]]) -> bool:
        dedans = False
        j = len(poly) - 1
        for i in range(len(poly)):
            yi, xi = poly[i]
            yj, xj = poly[j]
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                dedans = not dedans
            j = i
        return dedans
