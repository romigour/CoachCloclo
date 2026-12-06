"""Service des packs de cartes : vue, installation et construction en tâche de fond."""

import json
import threading
import time
from datetime import date

import pytest

from coach.parcours.models import BuildRequest, ParcoursError
from coach.parcours.packs import PackInfo, Packs, build_pack, merge_catalogue, pack_bbox
from coach.parcours.zone import ZoneStore, carreaux
from coach.services.packs import PacksService
from coach.services.parcours import ParcoursRunner
from tests.parcours.test_packs import Clock, FakePackSource, _build
from tests.parcours.test_zone import FakeDownloader

EPINAL = BuildRequest(nom="epinal", lat=48.1724, lon=6.4496, cote_km=20)
WAIT_S = 20.0


def _info(pack_id, nom, cree_le="2026-12-01", bbox=(48.6, 6.1, 48.8, 6.3)):
    return PackInfo(pack_id, nom, bbox, f"{pack_id}.zip", 10, "x" * 64, cree_le)


class BlockingDownloader(FakeDownloader):
    """Bloque le premier appel Overpass jusqu'à `release`."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def overpass(self, query, cancelled=None, progress=None):
        self.entered.set()
        assert self.release.wait(WAIT_S)
        return super().overpass(query, cancelled, progress)


class Env:
    def __init__(self, tmp_path, catalogue=None, fail=None, downloader=None):
        self.root = tmp_path / "cache"
        self.source = FakePackSource(tmp_path / "sortie", catalogue, fail=fail)
        self.downloader = downloader or FakeDownloader()
        self.runner = ParcoursRunner(store_factory=lambda: ZoneStore(self.root, FakeDownloader()))
        self.svc = PacksService(
            self.runner,
            packs_factory=lambda: Packs(self.root, self.source, now=Clock()),
            downloader_factory=lambda: self.downloader,
            today=lambda: date(2026, 12, 2),
        )

    def packs(self):
        return Packs(self.root, self.source, now=Clock())

    def wait(self):
        deadline = time.monotonic() + WAIT_S
        while self.svc.job().status == "running":
            assert time.monotonic() < deadline, "job jamais terminé"
            time.sleep(0.01)
        return self.svc.job()

    def install_by_hand(self, info, fiche=True):
        d = self.root / "packs"
        (d / "fiches").mkdir(parents=True, exist_ok=True)
        if fiche:
            (d / "fiches" / f"{info.id}.json").write_text(json.dumps(info.to_json()), encoding="utf-8")
        reg = d / "installes.json"
        ids = json.loads(reg.read_text(encoding="utf-8")) if reg.exists() else []
        reg.write_text(json.dumps(ids + [info.id]), encoding="utf-8")


def _by_id(view):
    return {p["id"]: p for p in view["packs"]}


def test_view_statuses(tmp_path):
    cat = merge_catalogue(
        merge_catalogue(None, _info("nancy-2026-12", "Nancy")),
        _info("metz-2026-12", "Metz", bbox=(49.0, 6.0, 49.2, 6.3)),
    )
    env = Env(tmp_path, cat)
    env.install_by_hand(_info("nancy-2026-12", "Nancy"), fiche=False)
    env.install_by_hand(_info("metz-2026-06", "Metz", "2026-06-01", bbox=(49.0, 6.0, 49.2, 6.3)))
    view = env.svc.view()
    packs = _by_id(view)
    assert set(packs) == {"nancy-2026-12", "metz-2026-06"}
    assert packs["nancy-2026-12"]["status"] == "installed"
    assert packs["metz-2026-06"]["status"] == "update"
    assert packs["metz-2026-06"]["cree_le"] == "2026-06-01"
    assert [p["nom"] for p in view["packs"]].count("Metz") == 1
    assert not [p for p in view["packs"] if p["status"] == "available"]
    assert view["catalogue_at"] is not None and view["job"] is None


def test_view_available_and_refused(tmp_path):
    env = Env(tmp_path, merge_catalogue(None, _info("toul-2026-12", "Toul")))
    (env.root / "packs").mkdir(parents=True)
    (env.root / "packs" / "refuses.json").write_text('["Toul"]', encoding="utf-8")
    p = _by_id(env.svc.view())["toul-2026-12"]
    assert p["status"] == "available" and p["refuse"] is True
    assert p["bbox"] == [48.6, 6.1, 48.8, 6.3] and p["centre"] == pytest.approx([48.7, 6.2])
    assert p["cote_km"] == 22 and p["taille"] == 10


def test_view_without_catalogue(tmp_path):
    env = Env(tmp_path, fail="catalogue")
    env.install_by_hand(_info("metz-2026-06", "Metz", "2026-06-01"))
    env.install_by_hand(_info("toul-2026-01", "Toul"), fiche=False)
    view = env.svc.view()
    packs = _by_id(view)
    assert view["catalogue_at"] is None
    assert packs["metz-2026-06"]["status"] == "installed"
    # Installé avant les fiches et absent du catalogue : affiché sans emprise.
    assert packs["toul-2026-01"]["nom"] == "Pack toul-2026-01"
    assert packs["toul-2026-01"]["bbox"] is None and packs["toul-2026-01"]["status"] == "installed"


def test_build_then_local_then_published(tmp_path):
    env = Env(tmp_path)
    job_id = env.svc.start_build(EPINAL)
    job = env.wait()
    assert (job.id, job.kind, job.pack_nom, job.status, job.error) == (job_id, "build", "Epinal", "done", None)
    assert env.packs().installed() == {"epinal-2026-12-02"}
    assert (env.root / "packs" / "locaux" / "epinal-2026-12-02.zip").is_file()
    p = _by_id(env.svc.view())["epinal-2026-12-02"]
    assert p["status"] == "local" and p["cote_km"] == 20 and p["nom"] == "Epinal"
    assert p["centre"] == [48.1724, 6.4496]
    assert p["bbox"] == pytest.approx(list(pack_bbox(48.1724, 6.4496, 10)))
    env.source.cat = merge_catalogue(None, _info("epinal-2027-01", "Epinal", "2027-01-01"))
    packs = _by_id(env.svc.view(refresh=True))
    assert packs["epinal-2026-12-02"]["status"] == "published"
    assert "epinal-2027-01" not in packs


def test_local_pack_after_clear_cache_reinstalls_from_zip(tmp_path):
    env = Env(tmp_path)
    env.svc.start_build(EPINAL)
    assert env.wait().status == "done"
    assert _by_id(env.svc.view())["epinal-2026-12-02"]["installe"] is True
    env.runner.clear_cache()
    assert env.packs().installed() == set()
    p = _by_id(env.svc.view())["epinal-2026-12-02"]
    assert (p["status"], p["installe"], p["cote_km"]) == ("local", False, 20)
    env.svc.start_install("epinal-2026-12-02")
    job = env.wait()
    assert (job.kind, job.pack_nom, job.status) == ("install", "Epinal", "done")
    assert env.source.downloads == 0
    assert env.packs().installed() == {"epinal-2026-12-02"}
    p = _by_id(env.svc.view())["epinal-2026-12-02"]
    assert (p["status"], p["installe"]) == ("local", True)
    # Un pack local non installé peut aussi être retiré de « Mes packs ».
    env.runner.clear_cache()
    env.svc.remove("epinal-2026-12-02", refuser=False)
    assert "epinal-2026-12-02" not in _by_id(env.svc.view())
    assert not (env.root / "packs" / "locaux" / "epinal-2026-12-02.zip").exists()


def test_build_refused_when_name_in_catalogue(tmp_path):
    env = Env(tmp_path, merge_catalogue(None, _info("epinal-2026-06", "Epinal")))
    with pytest.raises(ParcoursError) as e:
        env.svc.start_build(EPINAL)
    assert str(e.value) == (
        "Un pack « Epinal » existe déjà au catalogue : installe-le depuis l'onglet Disponibles."
    )
    assert env.svc.job() is None


def test_install_from_catalogue(tmp_path):
    info, _ = _build(tmp_path)
    env = Env(tmp_path, merge_catalogue(None, info))
    env.svc.start_install(info.id)
    job = env.wait()
    assert (job.kind, job.pack_nom, job.status) == ("install", "Nancy", "done")
    assert env.packs().installed() == {info.id}
    assert _by_id(env.svc.view())[info.id]["status"] == "installed"
    with pytest.raises(ParcoursError):
        env.svc.start_install("inconnu-2026-12")


def test_install_update_replaces_old_version(tmp_path):
    new = build_pack(
        "metz", 49.1193, 6.1757, 2.0, tmp_path / "travail", tmp_path / "sortie",
        FakeDownloader(), date(2026, 12, 1),
    )
    env = Env(tmp_path, merge_catalogue(None, new))
    env.install_by_hand(_info("metz-2026-06", "Metz", "2026-06-01", bbox=new.bbox))
    env.install_by_hand(_info("nancy-2026-12", "Nancy"))
    assert _by_id(env.svc.view())["metz-2026-06"]["status"] == "update"
    env.svc.start_install("metz-2026-06")
    assert env.wait().status == "done"
    assert env.packs().installed() == {"metz-2026-12-01", "nancy-2026-12"}
    assert env.packs().refused() == set()
    metz = [p for p in env.svc.view()["packs"] if p["nom"] == "Metz"]
    assert [(p["id"], p["status"]) for p in metz] == [("metz-2026-12-01", "installed")]


def _metz(tmp_path):
    return build_pack(
        "metz", 49.1193, 6.1757, 2.0, tmp_path / "travail", tmp_path / "sortie",
        FakeDownloader(), date(2026, 12, 1),
    )


def test_ensure_for_update_drops_old_version(tmp_path):
    new = _metz(tmp_path)
    env = Env(tmp_path, merge_catalogue(None, new))
    env.install_by_hand(_info("metz-2026-06", "Metz", "2026-06-01", bbox=new.bbox))
    assert env.packs().ensure_for(carreaux(new.bbox)) is True
    assert env.packs().installed() == {"metz-2026-12-01"}
    assert env.packs().refused() == set()
    metz = [p for p in env.svc.view()["packs"] if p["nom"] == "Metz"]
    assert [(p["id"], p["status"]) for p in metz] == [("metz-2026-12-01", "installed")]


def test_install_already_installed_version_not_downloaded(tmp_path):
    new = _metz(tmp_path)
    env = Env(tmp_path, merge_catalogue(None, new))
    env.packs().install(new, None, lambda: False)
    env.install_by_hand(_info("metz-2026-06", "Metz", "2026-06-01", bbox=new.bbox))
    downloads = env.source.downloads
    env.svc.start_install("metz-2026-06")
    assert env.wait().status == "done"
    assert env.source.downloads == downloads
    assert env.packs().installed() == {"metz-2026-12-01"}


def test_second_job_refused(tmp_path):
    env = Env(tmp_path, downloader=BlockingDownloader())
    env.svc.start_build(EPINAL)
    assert env.downloader.entered.wait(WAIT_S)
    with pytest.raises(ParcoursError):
        env.svc.start_build(EPINAL)
    with pytest.raises(ParcoursError):
        env.svc.start_install("nancy-2026-12")
    env.downloader.release.set()
    assert env.wait().status == "done"


def test_cancel_build(tmp_path):
    env = Env(tmp_path, downloader=BlockingDownloader())
    env.svc.start_build(EPINAL)
    assert env.downloader.entered.wait(WAIT_S)
    env.svc.cancel()
    env.downloader.release.set()
    assert env.wait().status == "cancelled"
    assert not list((env.root / "packs" / "locaux").glob("*.zip"))
    assert env.packs().installed() == set()


def test_clear_cache_refused_while_pack_job(tmp_path):
    env = Env(tmp_path, downloader=BlockingDownloader())
    env.svc.start_build(EPINAL)
    assert env.downloader.entered.wait(WAIT_S)
    assert env.runner.busy()
    with pytest.raises(ParcoursError):
        env.runner.clear_cache()
    env.svc.cancel()
    env.downloader.release.set()
    env.wait()
    assert not env.runner.busy()
    env.runner.clear_cache()


def test_remove_refused_while_busy(tmp_path):
    env = Env(tmp_path)
    env.install_by_hand(_info("metz-2026-06", "Metz"))
    with env.runner.hold():
        with pytest.raises(ParcoursError):
            env.svc.remove("metz-2026-06", refuser=False)
    env.svc.remove("metz-2026-06", refuser=True)
    assert env.packs().installed() == set() and env.packs().refused() == {"Metz"}


def test_proposal(tmp_path, monkeypatch):
    monkeypatch.delenv("COACH_UPDATE_REPO", raising=False)
    env = Env(tmp_path)
    env.svc.start_build(EPINAL)
    assert env.wait().status == "done"
    prop = env.svc.proposal("epinal-2026-12-02")
    assert prop["toml"] == 'nom = "epinal"\ncentre = [48.1724, 6.4496]\nrayon_km = 10\n'
    assert prop["url"].startswith(
        "https://github.com/romigour/CoachCloclo/new/master"
        "?filename=cartes%2Fpacks%2Fepinal.toml&value="
    )
    assert "message=Pack+de+cartes+%3A+Epinal" in prop["url"]
    with pytest.raises(ParcoursError):
        env.svc.proposal("nancy-2026-12")
    locaux = json.loads((env.root / "packs" / "locaux.json").read_text(encoding="utf-8"))
    assert locaux[0]["nom"] == "epinal"
    # Entrée écrite sans « nom » : déduit de l'id.
    del locaux[0]["nom"]
    (env.root / "packs" / "locaux.json").write_text(json.dumps(locaux), encoding="utf-8")
    assert env.svc.proposal("epinal-2026-12-02")["toml"].startswith('nom = "epinal"\n')
    # Supprimer un pack construit ici retire aussi son zip et sa proposition.
    env.svc.remove("epinal-2026-12-02", refuser=False)
    assert not (env.root / "packs" / "locaux" / "epinal-2026-12-02.zip").exists()
    with pytest.raises(ParcoursError):
        env.svc.proposal("epinal-2026-12-02")


def test_spec_toml_formats():
    from coach.parcours.packs import spec_toml

    assert spec_toml("toul", 48.675049, 5.89123, 7.5) == 'nom = "toul"\ncentre = [48.675, 5.8912]\nrayon_km = 7.5\n'


def test_build_request_validation():
    from pydantic import ValidationError

    for bad in ({"nom": "Épinal"}, {"nom": "e"}, {"cote_km": 25}, {"lat": 86}):
        with pytest.raises(ValidationError):
            BuildRequest(**{**EPINAL.model_dump(), **bad})



@pytest.mark.parametrize("pack_id", ["brest-2026-12-06", "brest-2026-12"])
def test_display_name_strips_day_and_month_suffix(tmp_path, pack_id):
    env = Env(tmp_path)
    env.svc.start_build(BuildRequest(nom="brest", lat=48.39, lon=-4.49, cote_km=20))
    assert env.wait().status == "done"
    path = env.root / "packs" / "locaux.json"
    locaux = json.loads(path.read_text(encoding="utf-8"))
    del locaux[0]["nom"]  # entrée écrite sans « nom » : déduit de l'id
    locaux[0]["info"]["id"] = pack_id
    path.write_text(json.dumps(locaux), encoding="utf-8")
    assert env.svc.proposal(pack_id)["toml"].startswith('nom = "brest"\n')
