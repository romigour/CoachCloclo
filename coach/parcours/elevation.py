"""Altitude : tuiles Terrarium, mosaïque, flou gaussien et échantillonnage bilinéaire."""

import io
import math

import numpy as np
from PIL import Image

ZOOM = 13
SIGMA_PX = 3.0
TILE_PX = 256


def _mercator_fraction(lat: float, lon: float) -> tuple[float, float]:
    """Fractions (x, y) dans [0, 1] en Web Mercator."""
    fx = (lon + 180.0) / 360.0
    fy = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0
    return fx, fy


def tile_xy(lat: float, lon: float, z: int = ZOOM) -> tuple[int, int]:
    """Indices (x, y) de la tuile contenant le point."""
    fx, fy = _mercator_fraction(lat, lon)
    n = 2**z
    return int(math.floor(fx * n)), int(math.floor(fy * n))


def tiles_for_bbox(
    south: float, west: float, north: float, east: float, z: int = ZOOM
) -> list[tuple[int, int]]:
    """Toutes les tuiles couvrant l'emprise."""
    x_min, y_max = tile_xy(south, west, z)
    x_max, y_min = tile_xy(north, east, z)
    return [
        (x, y) for y in range(y_min, y_max + 1) for x in range(x_min, x_max + 1)
    ]


def decode_terrarium(png: bytes) -> np.ndarray:
    """Décode une tuile Terrarium en altitudes (m), tableau 256×256 float32."""
    rgb = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"), dtype=np.float32)
    return rgb[..., 0] * 256.0 + rgb[..., 1] + rgb[..., 2] / 256.0 - 32768.0


def gaussian_blur(grid: np.ndarray, sigma: float) -> np.ndarray:
    """Flou gaussien séparable (rayon ceil(3σ), bords en reflect). σ=0 : aucun flou."""
    if sigma <= 0:
        return np.array(grid, dtype=np.float64)
    radius = math.ceil(3 * sigma)
    xs = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(xs**2) / (2 * sigma**2))
    kernel /= kernel.sum()
    out = np.asarray(grid, dtype=np.float64)
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (radius, radius)
        padded = np.pad(out, pad, mode="reflect")
        n = out.shape[axis]
        acc = np.zeros_like(out)
        for i, w in enumerate(kernel):
            acc += w * (padded[i : i + n, :] if axis == 0 else padded[:, i : i + n])
        out = acc
    return out


class ElevationGrid:
    """Mosaïque rectangulaire de tuiles, lissée, échantillonnable en (lat, lon)."""

    def __init__(self, data: np.ndarray, valid: np.ndarray, x0: int, y0: int, z: int):
        self._data = data
        self._valid = valid  # False là où l'altitude est absente ou contaminée par le flou
        self._x0 = x0  # indice de la tuile en haut à gauche
        self._y0 = y0
        self._z = z

    @classmethod
    def from_tiles(
        cls,
        tiles: dict[tuple[int, int], np.ndarray],
        z: int = ZOOM,
        sigma: float = SIGMA_PX,
    ) -> "ElevationGrid":
        xs = [x for x, _ in tiles]
        ys = [y for _, y in tiles]
        x0, y0 = min(xs), min(ys)
        shape = ((max(ys) - y0 + 1) * TILE_PX, (max(xs) - x0 + 1) * TILE_PX)
        mosaic = np.zeros(shape, dtype=np.float64)
        valid = np.zeros(shape, dtype=bool)
        for (x, y), tile in tiles.items():
            r, c = (y - y0) * TILE_PX, (x - x0) * TILE_PX
            mosaic[r : r + TILE_PX, c : c + TILE_PX] = tile
            valid[r : r + TILE_PX, c : c + TILE_PX] = True
        # Les trous sont remplis par la moyenne (évite des falaises) mais restent invalides.
        mosaic[~valid] = mosaic[valid].mean()
        blurred = gaussian_blur(mosaic, sigma)
        # Un pixel dont la fenêtre de flou touche un trou est invalide (support carré).
        radius = math.ceil(3 * sigma) if sigma > 0 else 0
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (radius, radius)
            padded = np.pad(valid, pad, mode="constant", constant_values=True)
            n = valid.shape[axis]
            out = valid.copy()
            for i in range(2 * radius + 1):
                out &= padded[i : i + n, :] if axis == 0 else padded[:, i : i + n]
            valid = out
        return cls(blurred, valid, x0, y0, z)

    def _pixel(self, lat: float, lon: float) -> tuple[float, float]:
        """Coordonnées continues dans la mosaïque ; data[r, c] est en (c + 0.5, r + 0.5)."""
        fx, fy = _mercator_fraction(lat, lon)
        n = 2**self._z
        px = fx * n * TILE_PX - self._x0 * TILE_PX
        py = fy * n * TILE_PX - self._y0 * TILE_PX
        return px, py

    def _neighbours(self, lat: float, lon: float):
        """(c0, r0, dx, dy) ou None si hors mosaïque ou voisin invalide."""
        px, py = self._pixel(lat, lon)
        u, v = px - 0.5, py - 0.5
        h, w = self._data.shape
        if not (0 <= u <= w - 1 and 0 <= v <= h - 1):
            return None
        c0, r0 = min(int(u), w - 2), min(int(v), h - 2)
        if not self._valid[r0 : r0 + 2, c0 : c0 + 2].all():
            return None
        return c0, r0, u - c0, v - r0

    def covers(self, lat: float, lon: float) -> bool:
        return self._neighbours(lat, lon) is not None

    def sample(self, lat: float, lon: float) -> float:
        """Altitude (m) par interpolation bilinéaire ; ValueError si non couvert."""
        alt = self.sample_or_none(lat, lon)
        if alt is None:
            raise ValueError("Point hors de la zone d'altitude chargée")
        return alt

    def sample_points(
        self, lats: np.ndarray, lons: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """(altitudes, couverts) de points, vectorisé (mêmes calculs que `sample`).

        L'altitude d'un point non couvert vaut NaN.
        """
        lats = np.asarray(lats, dtype=np.float64)
        lons = np.asarray(lons, dtype=np.float64)
        fx = (lons + 180.0) / 360.0
        fy = (1.0 - np.arcsinh(np.tan(np.radians(lats))) / np.pi) / 2.0
        n = 2**self._z
        u = fx * n * TILE_PX - self._x0 * TILE_PX - 0.5
        v = fy * n * TILE_PX - self._y0 * TILE_PX - 0.5
        h, w = self._data.shape
        inside = (u >= 0) & (u <= w - 1) & (v >= 0) & (v <= h - 1)
        # Hors mosaïque : indices ramenés dans la grille, le point reste non couvert.
        c0 = np.clip(np.where(inside, u, 0).astype(np.intp), 0, w - 2)
        r0 = np.clip(np.where(inside, v, 0).astype(np.intp), 0, h - 2)
        ok = self._valid
        cov = inside & ok[r0, c0] & ok[r0, c0 + 1] & ok[r0 + 1, c0] & ok[r0 + 1, c0 + 1]
        dx, dy = u - c0, v - r0
        d = self._data
        top = d[r0, c0] * (1 - dx) + d[r0, c0 + 1] * dx
        bot = d[r0 + 1, c0] * (1 - dx) + d[r0 + 1, c0 + 1] * dx
        return np.where(cov, top * (1 - dy) + bot * dy, np.nan), cov

    def sample_or_none(self, lat: float, lon: float) -> float | None:
        """Altitude (m) par interpolation bilinéaire, ou None si non couvert."""
        nb = self._neighbours(lat, lon)
        if nb is None:
            return None
        c0, r0, dx, dy = nb
        d = self._data
        top = d[r0, c0] * (1 - dx) + d[r0, c0 + 1] * dx
        bot = d[r0 + 1, c0] * (1 - dx) + d[r0 + 1, c0 + 1] * dx
        return float(top * (1 - dy) + bot * dy)
