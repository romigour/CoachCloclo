import gzip
import hashlib
import json
import zipfile
from datetime import date

import pytest
from typer.testing import CliRunner

import coach.cli as cli
from coach.parcours import packs, zone
from coach.parcours.packs import (
    ATTRIBUTION,
    PackInfo,
    build_pack,
    merge_catalogue,
    pack_bbox,
    pack_members,
    parse_catalogue,
)
from tests.parcours.test_zone import FakeDownloader

TODAY = date(2026, 12, 1)
NANCY = (48.6921, 6.1844)


def _build(tmp_path, dl=None, rayon=3.0):
    dl = dl or FakeDownloader()
    info = build_pack("nancy", *NANCY, rayon, tmp_path / "travail", tmp_path / "sortie", dl, TODAY)
    return info, dl


def test_pack_bbox_nancy():
    assert tuple(round(v, 3) for v in pack_bbox(*NANCY, 15)) == (48.557, 5.980, 48.827, 6.389)


def test_build_pack_contents(tmp_path):
    info, _ = _build(tmp_path)
    path = tmp_path / "sortie" / info.fichier
    assert info.id == "nancy-2026-12" and info.fichier == "nancy-2026-12.zip"
    assert info.nom == "Nancy" and info.cree_le == "2026-12-01"
    data = path.read_bytes()
    assert info.taille == len(data)
    assert info.sha256 == hashlib.sha256(data).hexdigest()
    bbox = pack_bbox(*NANCY, 3.0)
    with zipfile.ZipFile(path) as z:
        assert set(z.namelist()) == {"manifest.json"} | set(pack_members(tmp_path / "travail", bbox))
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["id"] == info.id and manifest["nom"] == "Nancy"
        assert manifest["attribution"] == ATTRIBUTION
        assert manifest["cree_le"] == "2026-12-01"
        assert manifest["bbox"] == list(bbox)
        osm = [n for n in z.namelist() if n.startswith("osm/")]
        assert osm
        for n in osm:
            doc = json.loads(gzip.decompress(z.read(n)))
            assert doc["pack"] == info.id
            assert "elements" in doc["payload"] and "fetched_at" in doc
        assert any(n.startswith("elevation/13/") for n in z.namelist())
    assert not list((tmp_path / "sortie").glob(".tmp-*"))


def test_build_pack_resumes(tmp_path):
    _build(tmp_path)
    dl = FakeDownloader()
    _build(tmp_path, dl)
    assert dl.overpass_calls == 0 and dl.tile_calls == 0


def test_merge_catalogue_replaces_same_nom():
    old = PackInfo("nancy-2026-06", "Nancy", (1, 2, 3, 4), "nancy-2026-06.zip", 1, "a", "2026-06-01")
    other = PackInfo("metz-2026-06", "Metz", (1, 2, 3, 4), "metz-2026-06.zip", 1, "b", "2026-06-01")
    new = PackInfo("nancy-2026-12", "Nancy", (1, 2, 3, 4), "nancy-2026-12.zip", 2, "c", "2026-12-01")
    cat = merge_catalogue(merge_catalogue(merge_catalogue(None, old), other), new)
    assert cat["version"] == 1 and cat["attribution"] == ATTRIBUTION
    assert [p.id for p in parse_catalogue(cat)] == ["metz-2026-06", "nancy-2026-12"]
    assert [p.id for p in parse_catalogue(merge_catalogue(None, new))] == ["nancy-2026-12"]


def test_parse_catalogue_rejects_bad_entries():
    good = PackInfo("a-2026-12", "A", (1, 2, 3, 4), "a.zip", 1, "x", "2026-12-01").to_json()
    bad = dict(good, fichier="../evil.zip")
    missing = {k: v for k, v in good.items() if k != "sha256"}
    cat = {"version": 1, "packs": [good, bad, missing, "nope"]}
    assert [p.id for p in parse_catalogue(cat)] == ["a-2026-12"]
    assert parse_catalogue({"version": 2, "packs": [good]}) == []
    assert parse_catalogue(None) == []


def test_cli_parcours_pack(tmp_path, monkeypatch):
    monkeypatch.setattr(zone, "HttpDownloader", lambda **kw: FakeDownloader())
    monkeypatch.setattr(packs, "fetch_catalogue", lambda repo=None: None)
    sortie = tmp_path / "out"
    r = CliRunner().invoke(
        cli.app,
        ["parcours-pack", "nancy", "--centre", "48.6921,6.1844", "--rayon-km", "3",
         "--sortie", str(sortie)],
    )
    assert r.exit_code == 0, r.output
    info = parse_catalogue(json.loads((sortie / "catalogue.json").read_text(encoding="utf-8")))[0]
    assert (sortie / info.fichier).is_file()
    assert info.sha256 in r.output and "Mo" in r.output


def test_cli_parcours_pack_bad_centre(tmp_path):
    r = CliRunner().invoke(cli.app, ["parcours-pack", "nancy", "--centre", "48.69", "--sortie", str(tmp_path)])
    assert r.exit_code == 2
