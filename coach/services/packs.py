"""Gestion des packs de cartes : vue d'ensemble, installation et construction.

Une seule opération longue (installation ou construction) à la fois, dans un thread
démon ; elle compte comme une activité de `ParcoursRunner` (`hold`), si bien que
« Vider le cache » est refusé tant qu'elle dure. Les packs construits sur ce poste
sont décrits dans `packs/locaux.json` (fiche, centre et rayon, pour la proposition).
"""

import json
import logging
import re
import threading
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Literal

from coach.files import write_atomic
from coach.parcours.models import BuildRequest, JobCancelled, ParcoursError
from coach.parcours.packs import (
    PackInfo,
    Packs,
    _bbox_ok,
    build_pack,
    display_name,
    pack_bbox,
    pack_repo,
    proposal_url,
    spec_toml,
)
from coach.parcours.zone import (
    Downloader,
    HttpDownloader,
    _Tenu,
    _verrou,
    default_packs,
    dlat_km,
)
from coach.services import CoachError
from coach.services.parcours import MSG_EN_COURS, ParcoursRunner

log = logging.getLogger(__name__)

PackJobKind = Literal["install", "build"]
PackJobStatus = Literal["running", "done", "error", "cancelled"]

LOCAUX_FILE = "locaux.json"
MSG_INSTALL_ECHEC = "Installation du pack impossible, réessaie plus tard"
MSG_BUILD_ECHEC = "Construction du pack impossible"
MSG_HORS_CARTE = "Ce pack déborde des limites de la carte : choisis un autre centre"
_SUFFIXE_DATE = re.compile(r"-\d{4}-\d{2}(-\d{2})?$")


@dataclass
class PackJob:
    id: str
    kind: PackJobKind
    pack_nom: str
    status: PackJobStatus
    detail: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class _Local:
    info: PackInfo
    centre: tuple[float, float]
    rayon_km: float
    nom: str  # identifiant du pack sans date (« epinal »), nom du fichier proposé


def _read_locaux(path: Path) -> dict[str, _Local]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, _Local] = {}
    for d in doc if isinstance(doc, list) else []:
        try:
            info = PackInfo.from_json(d["info"])
            lat, lon = (float(v) for v in d["centre"])
            nom = d.get("nom")
            if not isinstance(nom, str) or not nom:
                nom = _SUFFIXE_DATE.sub("", info.id)  # entrée écrite sans « nom »
            out[info.id] = _Local(info, (lat, lon), float(d["rayon_km"]), nom)
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _write_locaux(path: Path, locaux: dict[str, _Local]) -> None:
    doc = [
        {
            "info": loc.info.to_json(),
            "centre": list(loc.centre),
            "rayon_km": loc.rayon_km,
            "nom": loc.nom,
        }
        for loc in locaux.values()
    ]
    write_atomic(path, json.dumps(doc, ensure_ascii=False).encode("utf-8"))


def _view(
    info: PackInfo,
    status: str,
    refuse: bool,
    centre: tuple[float, float] | None = None,
    cote_km: float | None = None,
    installe: bool = True,
) -> dict:
    s, w, n, e = info.bbox
    return {
        "id": info.id,
        "nom": info.nom,
        "bbox": list(info.bbox),
        "centre": list(centre) if centre else [(s + n) / 2, (w + e) / 2],
        "cote_km": round(cote_km if cote_km is not None else (n - s) / dlat_km(1)),
        "taille": info.taille,
        "cree_le": info.cree_le,
        "status": status,
        "refuse": refuse,
        "installe": installe,
    }


def _unknown_view(pack_id: str) -> dict:
    """Pack installé dont ni la fiche ni le catalogue ne donnent l'emprise."""
    return {
        "id": pack_id,
        "nom": f"Pack {pack_id}",
        "bbox": None,
        "centre": None,
        "cote_km": None,
        "taille": 0,
        "cree_le": "",
        "status": "installed",
        "refuse": False,
        "installe": True,
    }


class PacksService:
    def __init__(
        self,
        runner: ParcoursRunner,
        packs_factory: Callable[[], Packs] = default_packs,
        downloader_factory: Callable[[], Downloader] = HttpDownloader,
        today: Callable[[], date] = date.today,
    ):
        self._runner = runner
        self._packs_factory = packs_factory
        self._downloader_factory = downloader_factory
        self._today = today
        self._lock = threading.Lock()
        self._job: PackJob | None = None  # seul le dernier job est conservé
        self._cancel = threading.Event()

    def _open(self) -> tuple[ExitStack, Packs]:
        """Un Packs neuf et la pile qui le ferme (`with stack:`)."""
        packs = self._packs_factory()
        stack = ExitStack()
        stack.callback(packs.close)
        return stack, packs

    @staticmethod
    def _locaux_path(packs: Packs) -> Path:
        return packs.root / "packs" / LOCAUX_FILE

    # -- vue --

    def view(self, refresh: bool = False) -> dict:
        stack, packs = self._open()
        with stack:
            try:
                catalogue = packs.catalogue(force=refresh)
            except Exception as e:  # filet : Packs.catalogue se rabat déjà sur la copie locale
                log.warning("Catalogue des packs illisible : %s", e)
                catalogue = []
            fetched_at = packs.catalogue_fetched_at()
            # Après le catalogue : un pack installé sans fiche lit son emprise dans sa copie.
            fiches = packs.fiches()
            installed = packs.installed()
            refused = packs.refused()
            locaux = _read_locaux(self._locaux_path(packs))

        au_catalogue: dict[str, PackInfo] = {}
        for p in catalogue:
            au_catalogue.setdefault(p.nom, p)
        out = []
        noms_installes = set()
        for pack_id in sorted(installed):
            info = fiches.get(pack_id)
            if info is None:
                out.append(_unknown_view(pack_id))
                continue
            noms_installes.add(info.nom)
            publie = au_catalogue.get(info.nom)
            local = locaux.get(pack_id)
            if local is not None:
                status = "published" if publie is not None else "local"
                out.append(_view(
                    info, status, info.nom in refused, local.centre, 2 * local.rayon_km
                ))
                continue
            if publie is not None and publie.id != info.id and publie.cree_le > info.cree_le:
                status = "update"
            else:
                status = "installed"
            out.append(_view(info, status, info.nom in refused))
        # Construit ici mais plus installé (cache vidé) : réinstallable depuis son zip.
        for pack_id, local in sorted(locaux.items()):
            if pack_id not in installed:
                info = local.info
                status = "published" if info.nom in au_catalogue else "local"
                out.append(_view(
                    info, status, info.nom in refused, local.centre, 2 * local.rayon_km,
                    installe=False,
                ))
        for nom, info in au_catalogue.items():
            if nom not in noms_installes:
                out.append(_view(info, "available", nom in refused))
        return {
            "packs": out,
            "catalogue_at": fetched_at.isoformat() if fetched_at else None,
            "job": self.job(),
        }

    # -- jobs --

    def job(self) -> PackJob | None:
        with self._lock:
            return None if self._job is None else replace(self._job)

    def cancel(self) -> None:
        with self._lock:
            if self._job is not None and self._job.status == "running":
                self._cancel.set()

    def _start(
        self, kind: PackJobKind, pack_nom: str, work: Callable[[PackJob, threading.Event], None]
    ) -> str:
        hold = ExitStack()
        with self._lock:
            if self._job is not None and self._job.status == "running":
                raise ParcoursError(MSG_EN_COURS)
            job = PackJob(id=uuid.uuid4().hex[:12], kind=kind, pack_nom=pack_nom, status="running")
            cancel = threading.Event()
            self._job, self._cancel = job, cancel
            # Compté avant le retour : « Vider le cache » est aussitôt refusé.
            hold.enter_context(self._runner.hold())
        try:
            threading.Thread(
                target=self._run, args=(job, cancel, hold, work), name="packs", daemon=True
            ).start()
        except BaseException:
            hold.close()
            self._finish(job, "error", MSG_INSTALL_ECHEC if kind == "install" else MSG_BUILD_ECHEC)
            raise
        return job.id

    def _set_detail(self, job: PackJob, text: str | None) -> None:
        with self._lock:
            job.detail = text

    def _finish(self, job: PackJob, status: PackJobStatus, error: str | None = None) -> None:
        with self._lock:
            job.status = status
            job.detail = None
            job.error = error

    def _run(
        self,
        job: PackJob,
        cancel: threading.Event,
        hold: ExitStack,
        work: Callable[[PackJob, threading.Event], None],
    ) -> None:
        echec = MSG_INSTALL_ECHEC if job.kind == "install" else MSG_BUILD_ECHEC
        status: PackJobStatus = "done"
        error = None
        try:
            with hold:  # libéré avant que le job ne paraisse terminé
                work(job, cancel)
        except JobCancelled:
            status = "cancelled"
        except CoachError as exc:
            status, error = "error", str(exc)
        except Exception:
            log.exception("Opération sur les packs échouée")
            status, error = "error", echec
        except BaseException:
            log.exception("Opération sur les packs interrompue")
            self._finish(job, "error", echec)
            raise
        self._finish(job, status, error)

    def start_install(self, pack_id: str) -> str:
        """Installe `pack_id` du catalogue ; pour un pack installé dont le catalogue a
        une version plus récente (`update`), installe cette version ; un pack construit
        ici et plus installé est réinstallé depuis son zip. Les autres versions
        installées du même nom sont ensuite supprimées."""
        stack, packs = self._open()
        with stack:
            local = _read_locaux(self._locaux_path(packs)).get(pack_id)
            zip_local = None
            if local is not None and pack_id not in packs.installed():
                zip_local = self._locaux_path(packs).parent / "locaux" / local.info.fichier
                if not zip_local.is_file():
                    zip_local = None
            catalogue = [] if zip_local is not None else packs.catalogue()
            info = local.info if zip_local is not None else next(
                (p for p in catalogue if p.id == pack_id), None
            )
            if info is None:
                ancien = packs.fiches().get(pack_id)
                recents = [
                    p for p in catalogue
                    if ancien is not None and p.nom == ancien.nom and p.cree_le > ancien.cree_le
                ]
                info = max(recents, key=lambda p: p.cree_le, default=None)
        if info is None:
            raise ParcoursError(f"Le pack « {pack_id} » n'est pas au catalogue.")

        def work(job: PackJob, cancel: threading.Event) -> None:
            stack, packs = self._open()
            with stack:
                if zip_local is not None:
                    self._set_detail(job, f"Installation du pack {info.nom}")
                    packs.install_zip(info, zip_local, cancel.is_set)
                elif info.id not in packs.installed():
                    packs.install(info, lambda text: self._set_detail(job, text), cancel.is_set)
                # Toujours sous `hold` : l'ancienne version cède la place (sans refus).
                for old_id in packs.drop_older(info):
                    self._drop_local(packs, old_id)

        return self._start("install", info.nom, work)

    def start_build(self, req: BuildRequest) -> str:
        rayon_km = req.cote_km / 2
        if not _bbox_ok(pack_bbox(req.lat, req.lon, rayon_km)):
            raise ParcoursError(MSG_HORS_CARTE)
        nom = display_name(req.nom)
        stack, packs = self._open()
        with stack:
            catalogue = packs.catalogue()
        if any(p.nom == nom for p in catalogue):
            raise ParcoursError(
                f"Un pack « {nom} » existe déjà au catalogue : "
                "installe-le depuis l'onglet Disponibles."
            )

        def work(job: PackJob, cancel: threading.Event) -> None:
            def progress(text: str) -> None:
                if cancel.is_set():
                    raise JobCancelled()
                self._set_detail(job, text)

            stack, packs = self._open()
            with stack:
                downloader = self._downloader_factory()
                close = getattr(downloader, "close", None)
                if close is not None:
                    stack.callback(close)
                sortie = packs.root / "packs" / "locaux"
                info = build_pack(
                    req.nom, req.lat, req.lon, rayon_km,
                    travail=packs.root, sortie=sortie, downloader=downloader,
                    today=self._today(), progress=progress,
                )
                zip_path = sortie / info.fichier
                try:
                    progress(f"Installation du pack {info.nom}")
                    packs.install_zip(info, zip_path, cancel.is_set)
                    self._add_local(packs, _Local(info, (req.lat, req.lon), rayon_km, req.nom))
                except BaseException:
                    zip_path.unlink(missing_ok=True)
                    raise

        return self._start("build", display_name(req.nom), work)

    # -- packs construits ici --

    def _add_local(self, packs: Packs, local: _Local) -> None:
        path = self._locaux_path(packs)
        with _Tenu(_verrou(path), lambda: False):
            locaux = _read_locaux(path)
            locaux[local.info.id] = local
            _write_locaux(path, locaux)

    def _drop_local(self, packs: Packs, pack_id: str) -> None:
        path = self._locaux_path(packs)
        with _Tenu(_verrou(path), lambda: False):
            locaux = _read_locaux(path)
            local = locaux.pop(pack_id, None)
            if local is None:
                return
            _write_locaux(path, locaux)
        (path.parent / "locaux" / local.info.fichier).unlink(missing_ok=True)

    def remove(self, pack_id: str, refuser: bool) -> None:
        """Supprime un pack installé (et, s'il a été construit ici, son zip)."""
        if self._runner.busy():
            raise ParcoursError(MSG_EN_COURS)
        stack, packs = self._open()
        with stack, self._runner.hold():
            if pack_id not in packs.installed() and pack_id in _read_locaux(self._locaux_path(packs)):
                self._drop_local(packs, pack_id)  # construit ici, plus installé : son zip seul
                return
            packs.remove(pack_id, refuser=refuser)
            self._drop_local(packs, pack_id)

    def proposal(self, pack_id: str) -> dict:
        """Lien GitHub qui propose le pack construit ici, et le fichier proposé."""
        stack, packs = self._open()
        with stack:
            local = _read_locaux(self._locaux_path(packs)).get(pack_id)
        if local is None:
            raise ParcoursError(f"Le pack « {pack_id} » n'a pas été construit sur ce poste.")
        nom = local.nom
        lat, lon = local.centre
        return {
            "url": proposal_url(nom, lat, lon, local.rayon_km, local.info.nom, pack_repo()),
            "toml": spec_toml(nom, lat, lon, local.rayon_km),
        }
