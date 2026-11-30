"""Calage du D+ : comparaison de notre chaîne d'altitude avec le D+ barométrique de la montre."""

import math
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coach import cli
from coach.parcours.calibration import SIGMAS, _score, calibrate
from coach.parcours.elevation import ZOOM, ElevationGrid
from coach.parcours.geo import resample
from coach.parcours.zone import Bbox, ZoneStore
from tests.fixtures.parcours.make_fixture import FIXTURE_DIR, FIXTURE_NOW, FIXTURE_START


class FixtureDownloader:
    """La fixture doit tout contenir : tout téléchargement est une erreur."""

    def overpass(self, query):
        raise AssertionError("Téléchargement Overpass inattendu")

    def elevation_tile(self, z, x, y):
        raise AssertionError(f"Téléchargement de tuile inattendu : {z}/{x}/{y}")


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "cache"
    shutil.copytree(FIXTURE_DIR, root)
    return ZoneStore(root, FixtureDownloader(), now=lambda: FIXTURE_NOW)


def _zigzag() -> list[tuple[float, float]]:
    """Zigzag de ~4 km dans la zone couverte, autour du départ de la fixture."""
    lat, lon = FIXTURE_START
    pts = []
    for k in range(8):
        dlat = 0.012 * (k % 2) - 0.006
        pts.append((lat + dlat, lon - 0.015 + 0.004 * k))
    return resample(pts, 20)


def _gpx(points, ele) -> str:
    rows = "".join(
        f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}"><ele>{ele(lat, lon):.1f}</ele></trkpt>'
        for lat, lon in points
    )
    return (
        '<?xml version="1.0"?><gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><trkseg>{rows}</trkseg></trk></gpx>"
    )


@pytest.fixture
def watch_gpx(tmp_path, store):
    """GPX dont l'altitude 'montre' est celle de la grille σ = 3 de la fixture."""
    pts = _zigzag()
    lat0, lon0 = FIXTURE_START
    bbox: Bbox = (lat0 - 0.012, lon0 - 0.022, lat0 + 0.012, lon0 + 0.022)
    grid = ElevationGrid.from_tiles(store.elevation_tiles(bbox), z=ZOOM, sigma=3.0)
    path = tmp_path / "montre.gpx"
    path.write_text(_gpx(pts, grid.sample), encoding="utf-8")
    return path


def test_score_zero_when_equal():
    assert _score([100], [100]) == 0


def test_score_is_mean_abs_log_ratio():
    assert _score([200, 50], [100, 100]) == pytest.approx(math.log(2))


def test_calibrate_returns_one_value_per_sigma(watch_gpx, store):
    rows, scores = calibrate([watch_gpx], store)
    assert set(scores) == set(SIGMAS)
    assert len(rows) == 1 and set(rows[0].computed_m) == set(SIGMAS)
    assert rows[0].reference_m > 0


def test_sigma_3_matches_its_own_reference(watch_gpx, store):
    _, scores = calibrate([watch_gpx], store)
    assert scores[3.0] < 0.02
    assert min(scores, key=scores.get) == 3.0


def test_file_without_elevation_is_skipped(tmp_path, store):
    p = tmp_path / "sans.gpx"
    lat, lon = FIXTURE_START
    p.write_text(
        '<?xml version="1.0"?><gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
        f'<trk><trkseg><trkpt lat="{lat}" lon="{lon}"/><trkpt lat="{lat + 0.01}" lon="{lon}"/>'
        "</trkseg></trk></gpx>",
        encoding="utf-8",
    )
    rows, _ = calibrate([p], store)
    assert rows == []


def test_cli_prints_table(watch_gpx, store, monkeypatch):
    monkeypatch.setattr(cli, "default_store", lambda: store)
    result = CliRunner().invoke(cli.app, ["parcours-calage", str(watch_gpx)])
    assert result.exit_code == 0, result.output
    assert "σ conseillé : 3.0" in result.output
    assert "Objectif : écart moyen ≤ 10 %" in result.output
    assert Path(watch_gpx).name in result.output
