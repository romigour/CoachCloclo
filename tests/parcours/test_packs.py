import gzip
import hashlib
import json
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

import coach.cli as cli
from coach.parcours import packs, zone
from coach.parcours.models import JobCancelled, ParcoursError, ZoneUnavailable
from coach.parcours.osm import SATURE
from coach.parcours.packs import (
    ATTRIBUTION,
    HttpPackSource,
    PackInfo,
    Packs,
    build_pack,
    merge_catalogue,
    pack_bbox,
    pack_members,
    parse_catalogue,
    replaced_file,
)
from coach.parcours.zone import ZoneStore, carreaux, default_store, elevation_keys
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
    assert info.id == "nancy-2026-12-01" and info.fichier == "nancy-2026-12-01.zip"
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


def test_pack_id_has_build_day(tmp_path):
    dl = FakeDownloader()
    info = build_pack("nancy", *NANCY, 3.0, tmp_path / "travail", tmp_path / "sortie", dl,
                      date(2026, 12, 6))
    assert info.id == "nancy-2026-12-06" and info.fichier == "nancy-2026-12-06.zip"
    with zipfile.ZipFile(tmp_path / "sortie" / info.fichier) as z:
        osm = [n for n in z.namelist() if n.startswith("osm/")]
        assert osm
        for n in osm:
            doc = json.loads(gzip.decompress(z.read(n)))
            assert doc["format"] == 2 and doc["pack"] == "nancy-2026-12-06"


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


def test_replaced_file_same_name_other_file():
    ancien = PackInfo("nancy-2026-12", "Nancy", (1, 2, 3, 4), "nancy-2026-12.zip", 1, "a", "2026-12-01")
    nouveau = PackInfo("nancy-2026-12-06", "Nancy", (1, 2, 3, 4), "nancy-2026-12-06.zip", 1, "b", "2026-12-06")
    autre = PackInfo("metz-2026-12-06", "Metz", (1, 2, 3, 4), "metz-2026-12-06.zip", 1, "c", "2026-12-06")
    publie = {"version": 1, "packs": [ancien.to_json()]}
    assert replaced_file(publie, nouveau) == "nancy-2026-12.zip"
    assert replaced_file(publie, ancien) is None
    assert replaced_file(publie, autre) is None
    assert replaced_file(None, nouveau) is None
    assert replaced_file({"version": 2, "packs": [ancien.to_json()]}, nouveau) is None
    assert replaced_file("illisible", nouveau) is None


def test_parse_catalogue_rejects_bad_entries():
    good = PackInfo("a-2026-12", "A", (1, 2, 3, 4), "a.zip", 1, "x", "2026-12-01").to_json()
    bad = dict(good, fichier="../evil.zip")
    missing = {k: v for k, v in good.items() if k != "sha256"}
    cat = {"version": 1, "packs": [good, bad, missing, "nope"]}
    assert [p.id for p in parse_catalogue(cat)] == ["a-2026-12"]
    assert parse_catalogue({"version": 2, "packs": [good]}) == []
    assert parse_catalogue(None) == []


@pytest.mark.parametrize("change", [
    {"bbox": [0, 0, 1e999, 1]},
    {"bbox": [0, 0, float("nan"), 1]},
    {"bbox": [-80, -170, 80, 170]},  # monde entier : jamais un pack de ville
    {"bbox": [2, 0, 1, 1]},  # sud > nord
    {"id": "../../x"},
    {"fichier": "..\\x.zip"},
])
def test_parse_catalogue_rejects_unsafe_values(change):
    good = PackInfo("a-2026-12", "A", (48.5, 6.0, 48.8, 6.4), "a.zip", 1, "x", "2026-12-01").to_json()
    assert parse_catalogue({"version": 1, "packs": [dict(good, **change)]}) == []


def test_catalogue_with_infinite_bbox_falls_back(tmp_path):
    raw = b'{"version": 1, "packs": [{"id": "a", "nom": "A", "bbox": [0, 0, 1e999, 1],' \
          b' "fichier": "a.zip", "taille": 1, "sha256": "x", "cree_le": "2026-12-01"}]}'

    class Src(FakePackSource):
        def catalogue(self):
            return raw

    store, _ = _store(tmp_path / "cache", Src(tmp_path))
    store.load(INSIDE)
    assert store.downloader.overpass_calls > 0


def test_cli_parcours_pack(tmp_path, monkeypatch):
    monkeypatch.setattr(zone, "HttpDownloader", lambda **kw: FakeDownloader())
    monkeypatch.setattr(packs, "fetch_catalogue", lambda repo=None, strict=False: None)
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


def _cli_pack_publie(tmp_path, monkeypatch, publie):
    monkeypatch.setattr(zone, "HttpDownloader", lambda **kw: FakeDownloader())
    monkeypatch.setattr(packs, "fetch_catalogue", lambda repo=None, strict=False: publie)
    sortie = tmp_path / "out"
    sortie.mkdir()
    (sortie / "remplace.txt").write_text("perime.zip", encoding="utf-8")
    r = CliRunner().invoke(
        cli.app,
        ["parcours-pack", "nancy", "--centre", "48.6921,6.1844", "--rayon-km", "3",
         "--sortie", str(sortie)],
    )
    return r, sortie


def test_cli_parcours_pack_writes_remplace(tmp_path, monkeypatch):
    ancien = PackInfo("nancy-2020-01-01", "Nancy", (1, 2, 3, 4), "nancy-2020-01-01.zip", 1, "a", "2020-01-01")
    r, sortie = _cli_pack_publie(tmp_path, monkeypatch, {"version": 1, "packs": [ancien.to_json()]})
    assert r.exit_code == 0, r.output
    assert (sortie / "remplace.txt").read_bytes() == b"nancy-2020-01-01.zip"


def test_cli_parcours_pack_removes_stale_remplace(tmp_path, monkeypatch):
    r, sortie = _cli_pack_publie(tmp_path, monkeypatch, None)
    assert r.exit_code == 0, r.output
    assert not (sortie / "remplace.txt").exists()


def _cli_pack(tmp_path, monkeypatch, reponse):
    """parcours-pack avec un catalogue publié simulé : `reponse` est un code HTTP ou
    une exception levée par httpx.get."""
    monkeypatch.setattr(zone, "HttpDownloader", lambda **kw: FakeDownloader())

    def get(url, **kw):
        if isinstance(reponse, Exception):
            raise reponse
        return httpx.Response(reponse, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    sortie = tmp_path / "out"
    r = CliRunner().invoke(
        cli.app,
        ["parcours-pack", "nancy", "--centre", "48.6921,6.1844", "--rayon-km", "3",
         "--sortie", str(sortie)],
    )
    return r, sortie


def test_cli_parcours_pack_catalogue_absent(tmp_path, monkeypatch):
    # 404 : pas encore de catalogue publié, on en crée un avec ce seul pack.
    r, sortie = _cli_pack(tmp_path, monkeypatch, 404)
    assert r.exit_code == 0, r.output
    cat = parse_catalogue(json.loads((sortie / "catalogue.json").read_text(encoding="utf-8")))
    assert [p.nom for p in cat] == ["Nancy"]


@pytest.mark.parametrize("reponse", [500, httpx.ReadTimeout("délai dépassé")])
def test_cli_parcours_pack_catalogue_illisible(tmp_path, monkeypatch, reponse):
    # Tout autre échec : on n'écrit pas un catalogue qui écraserait celui publié.
    r, sortie = _cli_pack(tmp_path, monkeypatch, reponse)
    assert r.exit_code == 1, r.output
    assert not (sortie / "catalogue.json").exists()
    assert "Catalogue publié illisible" in r.output


def test_fetch_catalogue_strict(monkeypatch):
    def get(url, **kw):
        return httpx.Response(200, content=b"pas du json", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    assert packs.fetch_catalogue() is None
    with pytest.raises(RuntimeError):
        packs.fetch_catalogue(strict=True)


def test_cli_parcours_pack_bad_centre(tmp_path):
    r = CliRunner().invoke(cli.app, ["parcours-pack", "nancy", "--centre", "48.69", "--sortie", str(tmp_path)])
    assert r.exit_code == 2


# --- Côté application ---

INSIDE = pack_bbox(*NANCY, 1.0)  # emprise d'une génération, dans le pack de 3 km
T0 = datetime(2026, 12, 2, tzinfo=timezone.utc)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class FakePackSource:
    """Sert un catalogue et des zips depuis un dossier ; compte les appels."""

    def __init__(self, folder, catalogue=None, fail=None, on_chunk=None):
        self.folder = Path(folder)
        self.cat = catalogue
        self.fail = fail
        self.on_chunk = on_chunk
        self.catalogue_calls = 0
        self.downloads = 0

    def catalogue(self):
        self.catalogue_calls += 1
        if self.fail == "catalogue":
            raise httpx.ConnectError("GitHub injoignable")
        return None if self.cat is None else json.dumps(self.cat).encode()

    def download(self, fichier, dest, on_bytes, cancelled):
        self.downloads += 1
        data = (self.folder / fichier).read_bytes()
        with open(dest, "wb") as f:
            for k in range(0, len(data), 1000):
                if self.on_chunk:
                    self.on_chunk()
                if cancelled():
                    raise JobCancelled()
                f.write(data[k:k + 1000])
                on_bytes(min(k + 1000, len(data)), len(data))


@pytest.fixture
def built(tmp_path):
    info, _ = _build(tmp_path)
    return info, tmp_path / "sortie"


def _store(root, source, clock=None, dl=None):
    clock = clock or Clock()
    return ZoneStore(root, dl or FakeDownloader(), now=clock, packs=Packs(root, source, now=clock)), clock


def test_pack_installed_then_no_overpass(tmp_path, built):
    info, folder = built
    src = FakePackSource(folder, merge_catalogue(None, info))
    store, _ = _store(tmp_path / "cache", src)
    store.load(INSIDE)
    assert store.downloader.overpass_calls == 0 and store.downloader.tile_calls == 0
    assert store.packs.installed() == {info.id}
    store.load(INSIDE)
    assert src.downloads == 1


def test_pack_tiles_never_stale(tmp_path, built):
    info, folder = built
    store, clock = _store(tmp_path / "cache", FakePackSource(folder, merge_catalogue(None, info)))
    store.load(INSIDE)
    clock.t = T0 + timedelta(days=400)
    store.load(INSIDE)
    assert store.downloader.overpass_calls == 0


def test_stale_tile_replaced_by_pack(tmp_path, built):
    info, folder = built
    root = tmp_path / "cache"
    old_clock = Clock(T0 - timedelta(days=200))
    ZoneStore(root, FakeDownloader(), now=old_clock).load(INSIDE)
    store, _ = _store(root, FakePackSource(folder, merge_catalogue(None, info)))
    store.load(INSIDE)
    assert store.downloader.overpass_calls == 0
    (i, j) = carreaux(INSIDE)[0]
    doc = json.loads(gzip.decompress((root / f"osm/{i}_{j}.json.gz").read_bytes()))
    assert doc["pack"] == info.id


def test_bad_sha_not_installed_falls_back(tmp_path, built):
    info, folder = built
    bad = PackInfo(**{**info.__dict__, "sha256": "0" * 64})
    root = tmp_path / "cache"
    store, _ = _store(root, FakePackSource(folder, merge_catalogue(None, bad)))
    store.load(INSIDE)
    assert store.downloader.overpass_calls > 0
    assert store.packs.installed() == set()
    assert not list(root.rglob(".tmp-*"))
    # Pack corrigé : installé à la génération suivante (catalogue relu après 24 h).
    store2, clock = _store(root, FakePackSource(folder, merge_catalogue(None, info)),
                           clock=Clock(T0 + timedelta(hours=25)))
    store2.packs.ensure_for(carreaux(INSIDE))
    assert store2.packs.installed() == {info.id}


@pytest.mark.parametrize("evil", ["../evil", "osm/../../evil", "/abs", "autre.txt"])
def test_zip_slip_rejected(tmp_path, evil):
    folder = tmp_path / "f"
    folder.mkdir()
    zpath = folder / "x-2026-12.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("osm/486_61.json.gz", b"ok")
        z.writestr(evil, b"evil")
    data = zpath.read_bytes()
    info = PackInfo("x-2026-12", "X", pack_bbox(*NANCY, 3.0), zpath.name, len(data),
                    hashlib.sha256(data).hexdigest(), "2026-12-01")
    root = tmp_path / "cache"
    packs_ = Packs(root, FakePackSource(folder, merge_catalogue(None, info)), now=Clock())
    assert packs_.ensure_for(carreaux(INSIDE)) is False
    assert packs_.installed() == set()
    assert not (root / "osm").exists()
    assert not (tmp_path / "evil").exists()


def test_github_down_no_catalogue_uses_overpass(tmp_path):
    root = tmp_path / "cache"
    store, _ = _store(root, FakePackSource(tmp_path, fail="catalogue"))
    store.load(INSIDE)
    plain = ZoneStore(tmp_path / "plain", FakeDownloader(), now=Clock())
    plain.load(INSIDE)
    assert store.downloader.overpass_calls == plain.downloader.overpass_calls > 0


def test_github_down_error_message_unchanged(tmp_path):
    class Down(FakeDownloader):
        def overpass(self, query, cancelled=None, progress=None):
            raise ZoneUnavailable(SATURE)

    store, _ = _store(tmp_path / "cache", FakePackSource(tmp_path, fail="catalogue"), dl=Down())
    with pytest.raises(ZoneUnavailable) as exc:
        store.load(INSIDE)
    assert str(exc.value) == SATURE


def test_catalogue_cached_24h(tmp_path, built):
    info, folder = built
    clock = Clock()
    src = FakePackSource(folder, merge_catalogue(None, info))
    p = Packs(tmp_path / "cache", src, now=clock)
    assert [x.id for x in p.catalogue()] == [info.id]
    clock.t = T0 + timedelta(hours=1)
    p.catalogue()
    assert src.catalogue_calls == 1
    clock.t = T0 + timedelta(hours=25)
    p.catalogue()
    assert src.catalogue_calls == 2
    src.fail = "catalogue"
    clock.t = T0 + timedelta(hours=50)
    assert [x.id for x in p.catalogue()] == [info.id]


def test_cancel_during_pack_download(tmp_path, built):
    info, folder = built
    state = {"n": 0}
    src = FakePackSource(folder, merge_catalogue(None, info),
                         on_chunk=lambda: state.update(n=state["n"] + 1))
    root = tmp_path / "cache"
    store, _ = _store(root, src)
    with pytest.raises(JobCancelled):
        store.load(INSIDE, cancelled=lambda: state["n"] >= 3)
    assert store.packs.installed() == set()
    assert not list(root.rglob(".tmp-*"))
    assert not (root / "osm").exists()


def test_pack_progress_message(tmp_path, built):
    info, folder = built
    seen = []
    store, _ = _store(tmp_path / "cache", FakePackSource(folder, merge_catalogue(None, info)))
    store.load(INSIDE, progress=seen.append)
    msgs = [m for m in seen if m.startswith("Téléchargement des cartes")]
    assert msgs[0] == "Téléchargement des cartes de Nancy (0 / 1 Mo)"
    assert msgs[-1] == "Téléchargement des cartes de Nancy (1 / 1 Mo)"


def test_tiles_outside_pack_still_overpass(tmp_path, built):
    info, folder = built
    store, _ = _store(tmp_path / "cache", FakePackSource(folder, merge_catalogue(None, info)))
    big = pack_bbox(*NANCY, 12.0)
    store.load(big)
    hors_pack = set(carreaux(big)) - set(carreaux(info.bbox))
    assert hors_pack and store.downloader.overpass_calls == len(hors_pack)


def test_unknown_catalogue_version_ignored(tmp_path, built):
    info, folder = built
    cat = dict(merge_catalogue(None, info), version=2)
    store, _ = _store(tmp_path / "cache", FakePackSource(folder, cat))
    store.load(INSIDE)
    assert store.packs.installed() == set() and store.downloader.overpass_calls > 0


def test_default_store_has_packs(monkeypatch, tmp_path):
    monkeypatch.setenv("COACH_HOME", str(tmp_path))
    monkeypatch.setenv("COACH_UPDATE_REPO", "moi/essai")
    store = default_store()
    try:
        assert isinstance(store.packs, Packs)
        assert store.packs.source.repo == "moi/essai"
    finally:
        store.close()
    monkeypatch.delenv("COACH_UPDATE_REPO")
    assert packs.pack_repo() == "romigour/CoachCloclo"


def test_http_pack_source(tmp_path):
    log = []

    def handler(request):
        log.append(str(request.url))
        if request.url.path.endswith("/catalogue.json"):
            return httpx.Response(404)
        return httpx.Response(200, content=b"x" * 150_000)

    src = HttpPackSource("moi/essai", transport=httpx.MockTransport(handler))
    assert src.catalogue() is None
    seen = []
    src.download("a.zip", tmp_path / "a.zip", lambda r, t: seen.append((r, t)), lambda: False)
    assert (tmp_path / "a.zip").read_bytes() == b"x" * 150_000
    assert seen[-1] == (150_000, 150_000)
    assert log[0] == "https://github.com/moi/essai/releases/download/cartes/catalogue.json"
    src.close()


# --- état local : fiches, suppression, refus, installation explicite ---------------


def _installed(tmp_path, built):
    info, folder = built
    root = tmp_path / "cache"
    src = FakePackSource(folder, merge_catalogue(None, info))
    p = Packs(root, src, now=Clock())
    assert p.ensure_for(carreaux(INSIDE)) is True
    return info, p, src, root


def _osm(root, info):
    return [root / f"osm/{i}_{j}.json.gz" for i, j in carreaux(info.bbox)]


def _elev(root, info):
    out = []
    for x, y in elevation_keys(info.bbox):
        for ext in ("png", "none"):
            out.append(root / f"elevation/13/{x}/{y}.{ext}")
    return out


def test_install_writes_fiche(tmp_path, built):
    info, p, _, root = _installed(tmp_path, built)
    assert p.fiches()[info.id] == info
    assert (root / "packs" / "fiches" / f"{info.id}.json").exists()


def test_remove_deletes_pack_tiles_and_registry(tmp_path, built):
    info, p, _, root = _installed(tmp_path, built)
    assert all(f.exists() for f in _osm(root, info))
    p.remove(info.id)
    assert not any(f.exists() for f in _osm(root, info))
    assert not any(f.exists() for f in _elev(root, info))
    assert info.id not in p.installed()
    assert not (root / "packs" / "fiches" / f"{info.id}.json").exists()


def test_remove_keeps_tiles_not_from_pack(tmp_path, built):
    info, p, _, root = _installed(tmp_path, built)
    i, j = carreaux(info.bbox)[0]
    f = root / f"osm/{i}_{j}.json.gz"
    f.write_bytes(gzip.compress(json.dumps({"elements": []}).encode()))
    p.remove(info.id)
    assert f.exists()


def test_remove_keeps_elevation_shared_with_other_pack(tmp_path):
    dl = FakeDownloader()
    a = build_pack("nancy", *NANCY, 3.0, tmp_path / "t", tmp_path / "s", dl, TODAY)
    b = build_pack("toul", NANCY[0] + 0.02, NANCY[1] + 0.02, 3.0, tmp_path / "t",
                   tmp_path / "s", dl, TODAY)
    assert set(elevation_keys(a.bbox)) & set(elevation_keys(b.bbox))
    root = tmp_path / "cache"
    p = Packs(root, FakePackSource(tmp_path / "s", None), now=Clock())
    p.install(a, None, lambda: False)
    p.install(b, None, lambda: False)
    p.remove(a.id)
    assert a.id not in p.installed() and b.id in p.installed()
    for x, y in elevation_keys(b.bbox):
        assert (root / f"elevation/13/{x}/{y}.png").exists() or (
            root / f"elevation/13/{x}/{y}.none").exists()


def test_remove_keeps_osm_tiles_covered_by_other_pack(tmp_path):
    dl = FakeDownloader()
    a = build_pack("nancy", *NANCY, 3.0, tmp_path / "t", tmp_path / "s", dl, TODAY)
    b = build_pack("toul", NANCY[0] + 0.02, NANCY[1] + 0.02, 3.0, tmp_path / "t",
                   tmp_path / "s", dl, TODAY)
    assert set(carreaux(a.bbox)) & set(carreaux(b.bbox))
    root = tmp_path / "cache"
    p = Packs(root, FakePackSource(tmp_path / "s", None), now=Clock())
    p.install(b, None, lambda: False)
    p.install(a, None, lambda: False)  # les carreaux communs portent l'id de a
    p.remove(a.id)
    assert all(f.exists() for f in _osm(root, b))


def test_remove_refuser_blocks_auto_install(tmp_path, built):
    info, p, src, root = _installed(tmp_path, built)
    p.remove(info.id, refuser=True)
    assert "Nancy" in p.refused()
    assert p.ensure_for(carreaux(INSIDE)) is False
    assert src.downloads == 1  # le seul téléchargement est l'installation initiale


def test_install_clears_refusal(tmp_path, built):
    info, p, _, _ = _installed(tmp_path, built)
    p.remove(info.id, refuser=True)
    p.install(info, None, lambda: False)
    assert info.id in p.installed() and p.refused() == set()


def test_installed_without_fiche_uses_catalogue(tmp_path, built):
    info, folder = built
    root = tmp_path / "cache"
    (root / "packs").mkdir(parents=True)
    (root / "packs" / "installes.json").write_text(json.dumps([info.id]), encoding="utf-8")
    p = Packs(root, FakePackSource(folder, merge_catalogue(None, info)), now=Clock())
    p.catalogue()  # copie locale du catalogue
    assert p.fiches()[info.id].bbox == info.bbox


def test_remove_legacy_unknown_pack(tmp_path):
    root = tmp_path / "cache"
    (root / "packs").mkdir(parents=True)
    (root / "packs" / "installes.json").write_text(json.dumps(["vieux-2026-01"]), encoding="utf-8")
    (root / "osm").mkdir()
    keep = root / "osm" / "1_1.json.gz"
    keep.write_bytes(b"x")
    p = Packs(root, FakePackSource(tmp_path, None), now=Clock())
    p.remove("vieux-2026-01")
    assert p.installed() == set() and keep.exists()


def test_remove_unknown_id_raises(tmp_path):
    p = Packs(tmp_path / "cache", FakePackSource(tmp_path, None), now=Clock())
    with pytest.raises(ParcoursError):
        p.remove("inconnu-2026-01")


def test_catalogue_force_refetches(tmp_path, built):
    info, folder = built
    src = FakePackSource(folder, merge_catalogue(None, info))
    p = Packs(tmp_path / "cache", src, now=Clock())
    p.catalogue()
    p.catalogue()
    assert src.catalogue_calls == 1
    p.catalogue(force=True)
    assert src.catalogue_calls == 2
    assert p.catalogue_fetched_at() == T0
