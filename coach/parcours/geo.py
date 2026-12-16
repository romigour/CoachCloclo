"""Outils géométriques : distances, projection locale, rééchantillonnage, côté choisi."""

import math
from dataclasses import dataclass

R_TERRE_M = 6_371_000.0

# Caps (degrés, 0 = nord, sens horaire) des huit directions.
BEARINGS: dict[str, float] = {
    "n": 0.0, "ne": 45.0, "e": 90.0, "se": 135.0, "s": 180.0, "so": 225.0, "o": 270.0, "no": 315.0,
}
SECTOR_HALF_DEG = 60.0  # écart admis de chaque côté de la direction
SECTOR_FREE_SHARE = 0.06  # autour du départ, en part de la distance : tous les côtés sont admis


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance en mètres entre deux points (lat, lon)."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * R_TERRE_M * math.asin(math.sqrt(h))


class LocalProjection:
    """Projection équirectangulaire en mètres autour d'une origine (lat, lon)."""

    def __init__(self, origin: tuple[float, float]):
        self.lat0, self.lon0 = origin
        self._kx = math.radians(1) * R_TERRE_M * math.cos(math.radians(self.lat0))
        self._ky = math.radians(1) * R_TERRE_M

    def to_xy(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.lon0) * self._kx, (lat - self.lat0) * self._ky

    def to_xy_np(self, lats, lons):
        """`to_xy` pour des tableaux numpy (ou des scalaires)."""
        return (lons - self.lon0) * self._kx, (lats - self.lat0) * self._ky

    def to_latlon(self, x: float, y: float) -> tuple[float, float]:
        return self.lat0 + y / self._ky, self.lon0 + x / self._kx


def resample(
    points: list[tuple[float, float]], step_m: float = 20
) -> list[tuple[float, float]]:
    """Points (lat, lon) régulièrement espacés le long de la ligne.

    Le premier et le dernier point d'origine sont toujours conservés.
    """
    if len(points) < 2:
        return list(points)
    out = [points[0]]
    prochain = step_m  # distance cumulée du prochain point à émettre
    cumul = 0.0
    for a, b in zip(points, points[1:]):
        seg = haversine_m(a, b)
        while seg > 0 and prochain < cumul + seg - 1e-6:
            t = (prochain - cumul) / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            prochain += step_m
        cumul += seg
    out.append(points[-1])
    return out


@dataclass(frozen=True)
class Sector:
    """Côté choisi pour une boucle, vu du départ."""

    bearing_deg: float
    free_m: float  # rayon autour du départ où tous les côtés sont admis

    def holds(self, x: float, y: float) -> bool:
        """Point à `x` m à l'est et `y` m au nord du départ, admis de ce côté ?"""
        if math.hypot(x, y) <= self.free_m:
            return True
        gap = (math.degrees(math.atan2(x, y)) - self.bearing_deg + 180) % 360 - 180
        return abs(gap) <= SECTOR_HALF_DEG


def sector_of(direction: str | None, distance_km: float) -> Sector | None:
    """Côté d'une demande de boucle ; None si la direction importe peu."""
    if direction is None:
        return None
    return Sector(BEARINGS[direction], SECTOR_FREE_SHARE * distance_km * 1000)
