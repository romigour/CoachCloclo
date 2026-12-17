"""Petits jeux de données synthétiques pour les tests du graphe."""

import math
from collections.abc import Callable
from random import Random

import numpy as np

from coach.parcours.geo import LocalProjection
from coach.parcours.osm import OsmData, OsmWay
from coach.parcours.poi import Poi, PoiCategory

ORIGIN = (45.0, 5.0)
_PROJ = LocalProjection(ORIGIN)
PATH = {"highway": "path"}

CENTER = 100
START = 500
SMALL_ISLAND_NODES = {500, 501}


def pt(x_m: float, y_m: float) -> tuple[float, float]:
    """Point (lat, lon) à x m à l'est et y m au nord de ORIGIN."""
    return _PROJ.to_latlon(x_m, y_m)


def xy(lat: float, lon: float) -> tuple[float, float]:
    return _PROJ.to_xy(lat, lon)


def way(
    way_id: int,
    nodes: list[int],
    xys: list[tuple[float, float]],
    tags: dict[str, str] | None = None,
) -> OsmWay:
    return OsmWay(way_id, list(nodes), [pt(x, y) for x, y in xys], dict(tags or PATH))


class FlatGrid:
    """Altitude constante ; `covered(lat, lon)` restreint la couverture."""

    def __init__(
        self, alt: float, covered: Callable[[float, float], bool] | None = None
    ):
        self.alt = alt
        self._covered = covered
        self.calls_outside = 0

    def covers(self, lat: float, lon: float) -> bool:
        return self._covered is None or self._covered(lat, lon)

    def _check(self, lat: float, lon: float) -> None:
        if not self.covers(lat, lon):
            self.calls_outside += 1
            raise ValueError("Point hors de la zone d'altitude chargée")

    def sample(self, lat: float, lon: float) -> float:
        self._check(lat, lon)
        return float(self.alt)

    def sample_points(self, lats, lons):
        """Version scalaire de ElevationGrid.sample_points (jamais `sample` hors couverture)."""
        cov = np.array([self.covers(float(a), float(o)) for a, o in zip(lats, lons)], dtype=bool)
        alts = np.array(
            [self.sample(float(a), float(o)) if c else np.nan for a, o, c in zip(lats, lons, cov)],
            dtype=np.float64,
        )
        return alts, cov


class RampGrid(FlatGrid):
    """Altitude croissante vers l'est : alt = slope × x (m depuis ORIGIN)."""

    def __init__(
        self, slope: float, covered: Callable[[float, float], bool] | None = None
    ):
        super().__init__(0.0, covered)
        self.slope = slope

    def sample(self, lat: float, lon: float) -> float:
        self._check(lat, lon)
        return self.slope * xy(lat, lon)[0]


class ProfileGrid(FlatGrid):
    """Altitude donnée par un profil d'ouest en est : `alts` aux abscisses `xs` (m depuis
    ORIGIN), interpolée entre elles et constante au-delà."""

    def __init__(self, xs: list[float], alts: list[float]):
        super().__init__(0.0)
        self.xs, self.alts = xs, alts

    def sample(self, lat: float, lon: float) -> float:
        self._check(lat, lon)
        return float(np.interp(xy(lat, lon)[0], self.xs, self.alts))


def cross_osm() -> OsmData:
    """Deux ways de 400 m qui se croisent en leur milieu (nœud CENTER)."""
    return OsmData(
        [
            way(1, [1, CENTER, 2], [(-200, 0), (0, 0), (200, 0)]),
            way(2, [3, CENTER, 4], [(0, -200), (0, 0), (0, 200)]),
        ],
        [],
    )


def straight_osm(length_m: float = 1000, tags: dict[str, str] | None = None) -> OsmData:
    """Un way rectiligne d'ouest en est, nœuds 1 → 2."""
    return OsmData([way(1, [1, 2], [(0, 0), (length_m, 0)], tags)], [])


def two_islands_osm(small_has_start: bool = True) -> OsmData:
    """Une grande île (carré + diagonale) et une petite île isolée à 2 km."""
    big = [
        way(10, [10, 11], [(0, 0), (300, 0)]),
        way(11, [11, 12], [(300, 0), (300, 300)]),
        way(12, [12, 13], [(300, 300), (0, 300)]),
        way(13, [13, 10], [(0, 300), (0, 0)]),
        way(14, [10, 12], [(0, 0), (300, 300)]),
    ]
    small_nodes = [START, 501] if small_has_start else [502, 501]
    small = [way(50, small_nodes, [(2000, 0), (2100, 0)])]
    return OsmData(big + small, [])


def rect_osm(
    width_m: float,
    height_m: float,
    side_tags: list[dict[str, str] | None] | None = None,
    extra: list[OsmWay] | None = None,
) -> OsmData:
    """Rectangle 1 (0,0) → 2 (w,0) → 3 (w,h) → 4 (0,h) → 1 ; arêtes 0 à 3 dans cet ordre.

    `side_tags` donne les tags de chaque côté ; `extra` ajoute des ways (arêtes 4, 5…).
    """
    w, h = width_m, height_m
    tags = side_tags or [None] * 4
    sides = [
        way(1, [1, 2], [(0, 0), (w, 0)], tags[0]),
        way(2, [2, 3], [(w, 0), (w, h)], tags[1]),
        way(3, [3, 4], [(w, h), (0, h)], tags[2]),
        way(4, [4, 1], [(0, h), (0, 0)], tags[3]),
    ]
    return OsmData(sides + list(extra or []), [])


def foothill_osm(trail_m: float, climb_tags: dict[str, str] | None = None) -> OsmData:
    """Départ 1 (0, 0), pied de côte 2 (2000, 0), sommet 3 (2600, 0) : 1 → 2 par une route
    résidentielle de 2 km ou par un sentier (nœud 4) long de `trail_m`, puis 2 → 3 par un
    sentier ou `climb_tags`."""
    h = math.sqrt((trail_m / 2) ** 2 - 1000**2)
    return OsmData(
        [
            way(1, [1, 2], [(0, 0), (2000, 0)], {"highway": "residential"}),
            way(2, [1, 4], [(0, 0), (1000, h)]),
            way(3, [4, 2], [(1000, h), (2000, 0)]),
            way(4, [2, 3], [(2000, 0), (2600, 0)], climb_tags),
        ],
        [],
    )


def one_hill_osm() -> OsmData:
    """Une seule colline à l'est du départ 1 : 1 → 2 par le « Chemin du Mont » (1 km), deux
    chemins plus longs par le nœud 5, et une boucle plate de 6 km à l'ouest. Altitude
    associée : `ProfileGrid([-2000, 0, 1000], [0, 0, 100])`."""
    mont = {"highway": "path", "name": "Chemin du Mont"}
    return OsmData(
        [
            way(1, [1, 2], [(0, 0), (1000, 0)], mont),
            way(2, [1, 5, 2], [(0, 0), (500, 400), (1000, 0)]),
            way(5, [5, 6], [(500, 400), (500, 460)]),
            way(3, [1, 10], [(0, 0), (0, -1500)]),
            way(4, [10, 11], [(0, -1500), (-1500, -1500)]),
            way(6, [11, 12], [(-1500, -1500), (-1500, 0)]),
            way(7, [12, 1], [(-1500, 0), (0, 0)]),
        ],
        [],
    )


# -- grilles pour la recherche ---------------------------------------------------


class FarHills(FlatGrid):
    """Plaine à l'ouest de `edge_m`, collines (comme HillGrid) à l'est."""

    def __init__(self, edge_m: float, amplitude: float, wavelength_m: float):
        super().__init__(300.0)
        self.edge_m = edge_m
        self.hills = HillGrid(amplitude, wavelength_m)

    def sample(self, lat: float, lon: float) -> float:
        self._check(lat, lon)
        return self.hills.sample(lat, lon) if xy(lat, lon)[0] >= self.edge_m else self.alt


class HillGrid(FlatGrid):
    """Collines : alt = base + amplitude × sin(2πx/λ) × sin(2πy/λ) (x, y en m)."""

    def __init__(self, amplitude: float, wavelength_m: float, base: float = 300.0):
        super().__init__(base)
        self.amplitude = amplitude
        self.wavelength_m = wavelength_m

    def sample(self, lat: float, lon: float) -> float:
        self._check(lat, lon)
        x, y = xy(lat, lon)
        k = 2 * math.pi / self.wavelength_m
        return self.alt + self.amplitude * math.sin(k * x) * math.sin(k * y)


def grid_node(i: int, j: int, n: int = 20) -> int:
    """Nœud de la rangée i (y = i × pas) et de la colonne j (x = j × pas)."""
    return 10_000 + i * n + j


def grid_osm(
    n: int = 20,
    step_m: float = 200,
    tags: Callable[[str, int], dict[str, str] | None] | None = None,
    wobble: int | None = None,
) -> OsmData:
    """Grille n × n de pas `step_m` : un way par rangée (« row », i) et par colonne
    (« col », j) ; `tags(kind, index)` donne leurs tags (chemin par défaut). `wobble` :
    graine qui décale chaque nœud d'un mètre au plus, pour des grilles à peine différentes."""
    rng = Random(wobble)
    shift = 0.0 if wobble is None else 1.0
    at = {
        (i, j): (j * step_m + rng.uniform(-shift, shift), i * step_m + rng.uniform(-shift, shift))
        for i in range(n)
        for j in range(n)
    }
    ways = []
    for i in range(n):
        ways.append(
            way(
                1 + i,
                [grid_node(i, j, n) for j in range(n)],
                [at[i, j] for j in range(n)],
                tags("row", i) if tags else None,
            )
        )
    for j in range(n):
        ways.append(
            way(
                1 + n + j,
                [grid_node(i, j, n) for i in range(n)],
                [at[i, j] for i in range(n)],
                tags("col", j) if tags else None,
            )
        )
    return OsmData(ways, [])


def shortcut_osm(detour: float, direct_tags: dict[str, str]) -> OsmData:
    """A (nœud 1, (0, 0)) → B (nœud 2, (1000, 0)) : une voie directe de 1 km avec
    `direct_tags`, et un sentier par le nœud 3 plus long d'un facteur `detour`."""
    h = 500 * math.sqrt(detour**2 - 1)
    return OsmData(
        [
            way(1, [1, 2], [(0, 0), (1000, 0)], direct_tags),
            way(2, [1, 3, 2], [(0, 0), (500, h), (1000, 0)]),
        ],
        [],
    )


def mixed_grid_osm(
    n: int = 20, step_m: float = 200, trail_detour: float = 1.4
) -> OsmData:
    """Grille n × n : rangées et colonnes paires en route résidentielle, impaires en
    sentier sinueux, plus long que la route d'un facteur `trail_detour` entre deux
    nœuds (point de forme intermédiaire décalé de côté)."""
    road = {"highway": "residential"}
    offset = step_m / 2 * math.sqrt(trail_detour**2 - 1)
    shape_id = 1_000_000
    ways = []
    for kind in ("row", "col"):
        for i in range(n):
            nodes: list[int] = []
            coords: list[tuple[float, float]] = []
            for j in range(n):
                if i % 2 and j:  # sentier : point de forme avant chaque nœud
                    a = (j - 0.5) * step_m
                    shape_id += 1
                    nodes.append(shape_id)
                    coords.append(
                        (a, i * step_m + offset) if kind == "row" else (i * step_m + offset, a)
                    )
                nodes.append(grid_node(i, j, n) if kind == "row" else grid_node(j, i, n))
                coords.append(
                    (j * step_m, i * step_m) if kind == "row" else (i * step_m, j * step_m)
                )
            tags = None if i % 2 else road
            ways.append(way(len(ways) + 1, nodes, coords, tags))
    return OsmData(ways, [])


# -- éléments Overpass bruts -----------------------------------------------------


def ring(xys: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Anneau fermé en (lat, lon) à partir de points (x, y) en mètres."""
    pts = [pt(x, y) for x, y in xys]
    return pts if pts[0] == pts[-1] else [*pts, pts[0]]


def node_el(id: int, x: float, y: float, tags: dict[str, str] | None = None) -> dict:
    """Nœud Overpass (type node, lat/lon) à (x, y) m de ORIGIN."""
    lat, lon = pt(x, y)
    return {"type": "node", "id": id, "lat": lat, "lon": lon, "tags": dict(tags or {})}


def way_el(
    id: int,
    xys: list[tuple[float, float]],
    tags: dict[str, str] | None = None,
    center: bool = False,
) -> dict:
    """Way Overpass : avec sa géométrie (`out geom`), ou le seul `center` (`out center`)."""
    el: dict = {"type": "way", "id": id, "tags": dict(tags or {})}
    if center:
        lat, lon = pt(*xys[0])
        el["center"] = {"lat": lat, "lon": lon}
    else:
        el["geometry"] = [{"lat": a, "lon": o} for a, o in (pt(x, y) for x, y in xys)]
    return el


def make_poi(
    osm_id: str,
    category: PoiCategory,
    x: float,
    y: float,
    name: str | None = "X",
    notable: bool = False,
    area: bool = False,
) -> Poi:
    """Point d'intérêt à (x, y) m de ORIGIN."""
    lat, lon = pt(x, y)
    return Poi(osm_id, category, name, lat, lon, notable, area)
