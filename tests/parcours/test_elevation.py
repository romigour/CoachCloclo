import io
import math

import numpy as np
import pytest
from PIL import Image

from coach.parcours.elevation import (
    ElevationGrid,
    decode_terrarium,
    gaussian_blur,
    tile_xy,
    tiles_for_bbox,
)


def _png_rgb(rgb):
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), rgb).save(buf, format="PNG")
    return buf.getvalue()


def _pixel_latlon(x0, y0, px, py, z=13):
    """Inverse Web Mercator : coordonnée pixel dans la tuile (x0, y0) -> (lat, lon)."""
    n = 2**z
    fx = (x0 * 256 + px) / 256 / n
    fy = (y0 * 256 + py) / 256 / n
    lon = fx * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * fy))))
    return lat, lon


def test_decode_terrarium_formula():
    png = _png_rgb((128, 100, 128))  # 128*256 + 100 + 0.5 - 32768 = 100.5
    arr = decode_terrarium(png)
    assert arr.shape == (256, 256)
    assert arr.dtype == np.float32
    assert arr[0, 0] == pytest.approx(100.5)


def test_tile_xy_known_value():
    assert tile_xy(48.8566, 2.3522) == (4149, 2818)  # Paris, z13


def test_tiles_for_bbox_covers_corners():
    tiles = tiles_for_bbox(48.80, 2.30, 48.90, 2.40)
    assert tile_xy(48.80, 2.30) in tiles
    assert tile_xy(48.90, 2.40) in tiles
    assert tile_xy(48.80, 2.40) in tiles
    assert tile_xy(48.90, 2.30) in tiles
    assert len(tiles) == len(set(tiles))


def test_blur_keeps_constant_and_reduces_noise():
    flat = np.full((64, 64), 200.0)
    assert gaussian_blur(flat, 3) == pytest.approx(flat)
    noisy = flat + np.random.default_rng(0).normal(0, 5, flat.shape)
    assert gaussian_blur(noisy, 3).std() < noisy.std() / 3


def test_blur_sigma_zero_is_identity():
    a = np.random.default_rng(1).normal(0, 5, (20, 20))
    assert gaussian_blur(a, 0) == pytest.approx(a)


def _ramp(offset):
    return np.tile(np.arange(256, dtype=np.float32) + offset, (256, 1))


def _vramp(offset):
    return _ramp(offset).T.copy()


X0, Y0 = 4149, 2818


def test_sample_bilinear_on_ramp_across_two_tiles():
    # data[r, c] est au centre de pixel (c + 0.5) : à la frontière (px=256) on attend 255.5
    grid = ElevationGrid.from_tiles({(X0, Y0): _ramp(0), (X0 + 1, Y0): _ramp(256)}, sigma=0)
    lat, lon = _pixel_latlon(X0 + 1, Y0, px=0.0, py=10)
    assert grid.sample(lat, lon) == pytest.approx(255.5, abs=0.01)
    lat, lon = _pixel_latlon(X0, Y0, px=100.5, py=10)  # centre de pixel
    assert grid.sample(lat, lon) == pytest.approx(100.0, abs=0.01)
    lat, lon = _pixel_latlon(X0, Y0, px=100.0, py=10)  # entre deux pixels
    assert grid.sample(lat, lon) == pytest.approx(99.5, abs=0.01)


def test_sample_bilinear_on_vertical_ramp_across_two_tiles():
    grid = ElevationGrid.from_tiles({(X0, Y0): _vramp(0), (X0, Y0 + 1): _vramp(256)}, sigma=0)
    lat, lon = _pixel_latlon(X0, Y0 + 1, px=10, py=0.0)
    assert grid.sample(lat, lon) == pytest.approx(255.5, abs=0.01)
    lat, lon = _pixel_latlon(X0, Y0, px=10, py=50.5)
    assert grid.sample(lat, lon) == pytest.approx(50.0, abs=0.01)


def test_hole_in_mosaic_is_not_covered():
    grid = ElevationGrid.from_tiles(
        {(X0, Y0): np.full((256, 256), 50.0), (X0 + 2, Y0): np.full((256, 256), 80.0)}
    )
    lat, lon = _pixel_latlon(X0 + 1, Y0, px=128, py=128)
    assert not grid.covers(lat, lon)
    with pytest.raises(ValueError):
        grid.sample(lat, lon)
    # contamination par le flou : juste à côté du trou, invalide aussi
    lat, lon = _pixel_latlon(X0, Y0, px=250, py=128)
    assert not grid.covers(lat, lon)
    # loin du trou : valeur vraie
    lat, lon = _pixel_latlon(X0, Y0, px=100, py=128)
    assert grid.sample(lat, lon) == pytest.approx(50.0)
    lat, lon = _pixel_latlon(X0 + 2, Y0, px=100, py=128)
    assert grid.sample(lat, lon) == pytest.approx(80.0)


def test_covers_false_outside_mosaic():
    x0, y0 = 4149, 2818
    grid = ElevationGrid.from_tiles({(x0, y0): _ramp(0)}, sigma=0)
    lat, lon = _pixel_latlon(x0 + 5, y0, px=10, py=10)
    assert not grid.covers(lat, lon)
    with pytest.raises(ValueError):
        grid.sample(lat, lon)


def test_sample_points_matches_scalar_sampling():
    grid = ElevationGrid.from_tiles(
        {(X0, Y0): np.full((256, 256), 50.0), (X0 + 2, Y0): _ramp(0)}
    )
    rng = np.random.default_rng(3)
    pts = [
        _pixel_latlon(X0 + int(rng.integers(-1, 4)), Y0 + int(rng.integers(-1, 2)),
                      px=float(rng.uniform(0, 256)), py=float(rng.uniform(0, 256)))
        for _ in range(500)
    ]
    lats = np.array([p[0] for p in pts])
    lons = np.array([p[1] for p in pts])
    alts, cov = grid.sample_points(lats, lons)
    assert cov.any() and not cov.all()
    for (lat, lon), a, c in zip(pts, alts, cov):
        assert c == grid.covers(lat, lon)
        if c:
            assert a == pytest.approx(grid.sample(lat, lon), abs=1e-9)
        else:
            assert math.isnan(a)
