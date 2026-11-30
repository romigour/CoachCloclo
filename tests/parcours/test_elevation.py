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


def test_sample_bilinear_on_ramp_across_two_tiles():
    x0, y0 = 4149, 2818
    grid = ElevationGrid.from_tiles(
        {(x0, y0): _ramp(0), (x0 + 1, y0): _ramp(256)}, sigma=0
    )
    lat, lon = _pixel_latlon(x0, y0, px=255.5, py=10)
    assert grid.covers(lat, lon)
    assert grid.sample(lat, lon) == pytest.approx(255.5, abs=0.01)


def test_covers_false_outside_mosaic():
    x0, y0 = 4149, 2818
    grid = ElevationGrid.from_tiles({(x0, y0): _ramp(0)}, sigma=0)
    lat, lon = _pixel_latlon(x0 + 5, y0, px=10, py=10)
    assert not grid.covers(lat, lon)
    with pytest.raises(ValueError):
        grid.sample(lat, lon)
