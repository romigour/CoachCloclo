"""Petits jeux de données synthétiques pour les tests du graphe."""

from collections.abc import Callable

from coach.parcours.geo import LocalProjection
from coach.parcours.osm import OsmData, OsmWay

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
