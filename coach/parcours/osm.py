"""OSM : requête Overpass, classification des voies, profils de coût, forêts."""

import math
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from coach.parcours.models import ZoneUnavailable
from coach.parcours.poi import Poi, poi_from_element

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
# Voies piétonnes ou cyclables qui peuvent longer une route (trottoir, piste, passage).
ROADSIDE_CANDIDATES: frozenset[str] = frozenset({"footway", "path", "cycleway"})
_BORD_DE_ROUTE = {"sidewalk", "crossing"}
_SMALL = {"residential", "unclassified"}
_ROAD = {"tertiary", "tertiary_link"}
_MAJOR = {"secondary", "secondary_link", "primary", "primary_link"}
_FOOT_OK = {"yes", "designated", "permissive"}
# Accès restreint : la voie est exclue sauf autorisation explicite des piétons.
_ACCES_RESTREINT = {
    "private", "no", "customers", "permit", "delivery", "agricultural", "forestry",
}
# Véhicules motorisés interdits ou réservés : voie considérée sans voitures.
_MOTEUR_RESTREINT = {"private", "agricultural", "forestry", "no"}
# Valeurs `highway` jamais retenues, filtrées dès la requête Overpass.
_EXCLUS_SERVEUR = (
    "motorway|trunk|motorway_link|trunk_link|construction|proposed|raceway|"
    "bus_guideway|abandoned|disused|platform|bus_stop|elevator|corridor"
)
SATURE = "Le service de cartes est saturé, réessaie dans une minute"


def is_roadside_tagged(tags: dict[str, str]) -> bool:
    """Trottoir ou passage taggé comme tel : il longe ou traverse une route."""
    if tags.get("highway") not in ROADSIDE_CANDIDATES:
        return False
    return any(tags.get(k) in _BORD_DE_ROUTE for k in ("footway", "cycleway", "path"))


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
    acces_ferme = tags.get("access") in _ACCES_RESTREINT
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
    # Trottoir ou passage taggé : au bord de la circulation, même s'il est interdit
    # aux véhicules motorisés. La classe définitive dépend de la route longée (graphe).
    if is_roadside_tagged(tags):
        return "small_road"
    # Accès réservé aux piétons ou interdit aux véhicules motorisés.
    if (
        tags.get("motor_vehicle") in _MOTEUR_RESTREINT
        or tags.get("motorcar") == "no"
        or acces_ferme
    ):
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


def no_waypoint(tags: dict[str, str]) -> bool:
    """Allée de parking ou voie d'accès privée : jamais de point de passage dessus."""
    return tags.get("highway") == "service" and tags.get("service") in (
        "parking_aisle",
        "driveway",
    )


_LOISIRS_VERTS = "park|garden|nature_reserve"


def overpass_query(south: float, west: float, north: float, east: float) -> str:
    """Requête Overpass en trois blocs : voies, forêts, parcs et eau (géométrie) ;
    points d'intérêt (étiquettes et centre) ; itinéraires de randonnée (membres)."""
    bbox = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
    return (
        "[out:json][timeout:90];("
        f'way["highway"]["highway"!~"^({_EXCLUS_SERVEUR})$"]({bbox});'
        f'way["landuse"="forest"]({bbox});'
        f'way["natural"="wood"]({bbox});'
        f'relation["type"="multipolygon"]["landuse"="forest"]({bbox});'
        f'relation["type"="multipolygon"]["natural"="wood"]({bbox});'
        f'way["leisure"~"^({_LOISIRS_VERTS})$"]({bbox});'
        f'relation["type"="multipolygon"]["leisure"~"^({_LOISIRS_VERTS})$"]({bbox});'
        f'way["waterway"~"^(river|canal|stream|riverbank)$"]({bbox});'
        f'way["natural"~"^(water|coastline)$"]({bbox});'
        f'relation["type"="multipolygon"]["natural"="water"]({bbox});'
        ");out body geom;"
        "("
        f'nwr["tourism"~"^(viewpoint|attraction|artwork)$"]({bbox});'
        f'nwr["natural"~"^(peak|waterfall|cave_entrance)$"]({bbox});'
        f'nwr["historic"~"^(castle|fort|manor|ruins|archaeological_site|monument|memorial)$"]({bbox});'
        f'nwr["man_made"="lighthouse"]({bbox});'
        f'nwr["man_made"="tower"]["tower:type"="observation"]({bbox});'
        f'nwr["amenity"="place_of_worship"]({bbox});'
        f'nwr["building"~"^(church|chapel|cathedral)$"]({bbox});'
        f'nwr["natural"="tree"]["denotation"="natural_monument"]({bbox});'
        f'nwr["natural"="tree"]["wikidata"]({bbox});'
        f'nwr["leisure"="garden"]({bbox});'
        f'nwr["man_made"="bridge"]["wikidata"]({bbox});'
        ");out tags center;"
        f'relation["route"~"^(hiking|foot)$"]({bbox});out body;'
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
    parks: list[list[tuple[float, float]]] = field(default_factory=list)  # anneaux
    # river, canal, coastline
    water_lines: list[list[tuple[float, float]]] = field(default_factory=list)
    streams: list[list[tuple[float, float]]] = field(default_factory=list)  # waterway=stream
    # natural=water, waterway=riverbank
    water_rings: list[list[tuple[float, float]]] = field(default_factory=list)
    hiking_ways: set[int] = field(default_factory=set)  # ids des ways d'un itinéraire
    pois: list[Poi] = field(default_factory=list)
    # False si un carreau à l'ancien format (sans parcs, eau ni points d'intérêt) a servi
    complete: bool = True


def _coords(geometry: list[dict]) -> list[tuple[float, float]]:
    return [(p["lat"], p["lon"]) for p in geometry]


def _est_foret(tags: dict[str, str]) -> bool:
    return tags.get("landuse") == "forest" or tags.get("natural") == "wood"


def _est_parc(tags: dict[str, str]) -> bool:
    return tags.get("leisure") in _LOISIRS_VERTS.split("|")


def _est_plan_d_eau(tags: dict[str, str]) -> bool:
    return tags.get("natural") == "water" or tags.get("waterway") == "riverbank"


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


def _ajouter_surface_ou_eau(
    data: OsmData, tags: dict[str, str], coords: list[tuple[float, float]]
) -> None:
    """Classe un way hors voirie : forêt, parc, plan d'eau, cours d'eau ou côte."""
    ferme = len(coords) >= 4 and coords[0] == coords[-1]
    if _est_foret(tags) and ferme:
        data.forests.append(coords)
    if _est_parc(tags) and ferme:
        data.parks.append(coords)
    if _est_plan_d_eau(tags):
        if ferme:
            data.water_rings.append(coords)
    elif len(coords) >= 2:
        if tags.get("waterway") in ("river", "canal") or tags.get("natural") == "coastline":
            data.water_lines.append(coords)
        elif tags.get("waterway") == "stream":
            data.streams.append(coords)


def parse_overpass(payload: dict) -> OsmData:
    """Extrait voies, forêts, parcs, eau, itinéraires de randonnée et points d'intérêt.

    Une réponse tronquée par Overpass (délai ou mémoire dépassés, signalés par un
    `remark` « runtime error » malgré un HTTP 200) lève ZoneUnavailable.
    """
    if "runtime error" in str(payload.get("remark") or ""):
        raise ZoneUnavailable(SATURE)
    data = OsmData([], [])
    vus: set[str] = set()
    for el in payload.get("elements", []):
        tags = el.get("tags") or {}
        kind = el.get("type")
        if kind == "way":
            geometry = el.get("geometry") or []
            if any(p is None for p in geometry):
                continue  # point hors de l'emprise demandée ou géométrie incomplète
            coords = _coords(geometry)
            if "highway" in tags:
                coherent = len(el.get("nodes", [])) == len(coords)
                if classify(tags) is not None and len(coords) >= 2 and coherent:
                    data.ways.append(OsmWay(el["id"], list(el.get("nodes", [])), coords, tags))
            else:
                _ajouter_surface_ou_eau(data, tags, coords)
        elif kind == "relation":
            if tags.get("route") in ("hiking", "foot"):
                data.hiking_ways.update(
                    m["ref"]
                    for m in el.get("members", [])
                    if m.get("type") == "way" and "ref" in m
                )
            if _est_foret(tags) or _est_parc(tags) or _est_plan_d_eau(tags):
                segments = [
                    _coords(m["geometry"])
                    for m in el.get("members", [])
                    if m.get("role") == "outer" and m.get("geometry")
                ]
                anneaux = _joindre_anneaux(segments)
                if _est_foret(tags):
                    data.forests.extend(anneaux)
                if _est_parc(tags):
                    data.parks.extend(anneaux)
                if _est_plan_d_eau(tags):
                    data.water_rings.extend(anneaux)
        # Un point d'intérêt vient d'un nœud ou d'un élément portant `center`.
        poi = poi_from_element(el)
        if poi is not None and poi.osm_id not in vus:
            vus.add(poi.osm_id)
            data.pois.append(poi)
    return data


# Côté (degrés) des cellules de l'index des forêts : grille des boîtes englobantes et
# bandes de latitude des segments.
FOREST_CELL_DEG = 0.01
# Au-delà, un polygone n'est pas inscrit cellule par cellule (une très grande forêt
# serait coûteuse à indexer) : il est testé par sa boîte englobante.
_MAX_CELLS_PER_POLY = 10_000


class _Polygon:
    """Anneau dont les segments sont rangés par bande de latitude."""

    def __init__(self, poly: list[tuple[float, float]], cell: float):
        lats = [p[0] for p in poly]
        lons = [p[1] for p in poly]
        self.box = (min(lats), max(lats), min(lons), max(lons))
        self._cell = cell
        self._rows: dict[int, list[tuple[float, float, float, float]]] = {}
        j = len(poly) - 1
        for i in range(len(poly)):
            yi, xi = poly[i]
            yj, xj = poly[j]
            j = i
            if yi == yj:
                continue  # horizontal : jamais traversé par le rayon
            seg = (yi, xi, yj, xj)
            for r in range(math.floor(min(yi, yj) / cell), math.floor(max(yi, yj) / cell) + 1):
                self._rows.setdefault(r, []).append(seg)

    def contains(self, lat: float, lon: float) -> bool:
        """Rayon pair-impair restreint aux segments de la bande du point."""
        dedans = False
        for yi, xi, yj, xj in self._rows.get(math.floor(lat / self._cell), ()):
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                dedans = not dedans
        return dedans


class ForestIndex:
    """Test d'appartenance à une forêt (rayon pair-impair).

    Index spatial en grille : chaque cellule connaît les polygones dont la boîte la
    touche, et chaque polygone range ses segments par bande de latitude ; un test ne
    parcourt que les segments de la bande du point.
    """

    def __init__(
        self, polygons: list[list[tuple[float, float]]], cell: float = FOREST_CELL_DEG
    ):
        self._cell = cell
        self._polys: list[_Polygon] = []
        self._grid: dict[tuple[int, int], list[int]] = {}
        self._big: list[int] = []  # polygones hors grille (boîte trop grande)
        for poly in polygons:
            if len(poly) < 3:
                continue
            k = len(self._polys)
            p = _Polygon(poly, cell)
            self._polys.append(p)
            lat0, lat1, lon0, lon1 = p.box
            i0, i1 = math.floor(lat0 / cell), math.floor(lat1 / cell)
            j0, j1 = math.floor(lon0 / cell), math.floor(lon1 / cell)
            if (i1 - i0 + 1) * (j1 - j0 + 1) > _MAX_CELLS_PER_POLY:
                self._big.append(k)
                continue
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    self._grid.setdefault((i, j), []).append(k)

    def contains_many(self, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
        """`contains` pour des tableaux de points ; seuls les points d'une cellule
        touchée par une forêt sont testés un à un."""
        lats = np.asarray(lats, dtype=np.float64)
        lons = np.asarray(lons, dtype=np.float64)
        out = np.zeros(len(lats), dtype=bool)
        if not self._polys:
            return out
        cand = np.zeros(len(lats), dtype=bool)
        if self._grid:
            keys = np.array(list(self._grid), dtype=np.int64)
            i = np.floor(lats / self._cell).astype(np.int64)
            j = np.floor(lons / self._cell).astype(np.int64)
            # Clé unique d'une cellule (indices bornés : latitude et longitude en degrés).
            span = 2 * int(round(360 / self._cell)) + 1
            cand |= np.isin(i * span + j, keys[:, 0] * span + keys[:, 1])
        for k in self._big:
            lat0, lat1, lon0, lon1 = self._polys[k].box
            cand |= (lats >= lat0) & (lats <= lat1) & (lons >= lon0) & (lons <= lon1)
        idx = np.flatnonzero(cand)
        la, lo = lats[idx].tolist(), lons[idx].tolist()
        out[idx] = [self.contains(a, o) for a, o in zip(la, lo)]
        return out

    def contains(self, lat: float, lon: float) -> bool:
        cell = (math.floor(lat / self._cell), math.floor(lon / self._cell))
        for k in (*self._grid.get(cell, ()), *self._big):
            p = self._polys[k]
            lat0, lat1, lon0, lon1 = p.box
            if lat < lat0 or lat > lat1 or lon < lon0 or lon > lon1:
                continue
            if p.contains(lat, lon):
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
