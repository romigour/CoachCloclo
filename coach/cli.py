"""Commandes `coach` : start, doctor, login-garmin, update."""

import getpass
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

import typer
import uvicorn

from coach.api.app import create_app
from coach.api.deps import hash_pin, valid_pin
from coach.config import load_settings, save_settings, tokenstore_dir
from coach.doctor import DEFAULT_PORT, fix, run_checks
from coach.garmin.client import GarminClient
from coach.garmin.port import GarminAuthRequired, GarminRateLimited, GarminUnavailable
from coach.llm.provider import provider_from_settings

app = typer.Typer(help="CoachCloclo : plans running/trail à partir de tes données Garmin.",
                  no_args_is_help=True, add_completion=False)


@app.callback()
def _main() -> None:
    """Force l'UTF-8 en sortie (consoles Windows cp1252, CI) pour les ✓/✗/→."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _ask_pin() -> str:
    while True:
        pin = typer.prompt("PIN pour le mode LAN (4 à 12 chiffres)", hide_input=True,
                           confirmation_prompt=True)
        if valid_pin(pin):
            return pin
        typer.echo("Le PIN doit contenir de 4 à 12 chiffres.")


@app.command()
def start(lan: bool = typer.Option(False, "--lan", help="Écoute sur le réseau local (PIN requis)"),
          port: int = typer.Option(DEFAULT_PORT, "--port"),
          no_browser: bool = typer.Option(False, "--no-browser", help="N'ouvre pas le navigateur")):
    """Lance l'application web locale."""
    if lan and not load_settings().pin_hash:
        settings = load_settings()
        settings.pin_hash = hash_pin(_ask_pin())
        save_settings(settings)
        typer.echo("PIN enregistré.")
    web = create_app(
        lan=lan,
        garmin_factory=lambda: GarminClient.from_tokens(tokenstore_dir()),
        llm_factory=lambda: provider_from_settings(load_settings()),
    )
    if not no_browser:
        threading.Timer(1.0, webbrowser.open, args=(f"http://127.0.0.1:{port}",)).start()
    uvicorn.run(web, host="0.0.0.0" if lan else "127.0.0.1", port=port)


@app.command()
def doctor(fix_issues: bool = typer.Option(False, "--fix", help="Tente de corriger les problèmes"),
           offline: bool = typer.Option(False, "--offline", help="Ne teste ni Claude ni Garmin")):
    """Vérifie l'installation."""
    def show(checks):
        for c in checks:
            typer.echo(f"{'✓' if c.ok else '✗'} {c.name} : {c.detail}")
            if not c.ok and c.fix_hint:
                typer.echo(f"    → {c.fix_hint}")

    checks = run_checks(live=not offline, offline=offline)
    show(checks)
    failed = [c for c in checks if not c.ok]
    if failed and fix_issues:
        for c in failed:
            if c.fixable:
                typer.echo(f"Correction de {c.name}…")
                typer.echo("  corrigé" if fix(c, echo=typer.echo) else "  échec de la correction")
        typer.echo("\nNouvelle vérification :")
        checks = run_checks(live=not offline, offline=offline)
        show(checks)
        failed = [c for c in checks if not c.ok]
    if failed:
        raise typer.Exit(1)


def login_garmin_flow() -> None:
    """Connexion Garmin interactive (email, mot de passe masqué, MFA éventuel)."""
    email = typer.prompt("Email Garmin")
    password = getpass.getpass("Mot de passe Garmin : ")
    store = tokenstore_dir()
    try:
        status, result = GarminClient.start_login(email, password, store)
        if status == "needs_mfa":
            code = typer.prompt("Code MFA reçu par email ou SMS")
            GarminClient.finish_login(result, code, store)
    except GarminAuthRequired as e:
        typer.echo(f"Connexion refusée : {e}")
        raise typer.Exit(1) from e
    except (GarminRateLimited, GarminUnavailable) as e:
        typer.echo(f"Garmin ne répond pas correctement : {e}")
        raise typer.Exit(1) from e
    typer.echo("Connecté à Garmin.")


@app.command("login-garmin")
def login_garmin():
    """Connecte CoachCloclo à ton compte Garmin."""
    login_garmin_flow()


@app.command("parcours-calage")
def parcours_calage(fichiers: list[Path] = typer.Argument(..., help="Traces GPX exportées de Garmin Connect")):
    """Compare le D+ calculé (par flou σ) au D+ de la montre pour régler le générateur de parcours."""
    # Import tardif : numpy, Pillow, httpx et gpxpy ne se chargent que pour cette commande.
    from coach.parcours.calibration import SIGMAS, calibrate
    from coach.parcours.zone import default_store

    store = default_store()
    try:
        rows, scores = calibrate(
            list(fichiers), store, SIGMAS, warn=lambda m: typer.echo(f"Attention : {m}")
        )
    finally:
        store.close()
    if not rows:
        typer.echo("Aucun fichier exploitable.")
        raise typer.Exit(1)
    head = f"{'Fichier':<32}{'D+ montre':>10}" + "".join(f"{'σ=' + str(s):>10}" for s in SIGMAS)
    typer.echo(head)
    for r in rows:
        typer.echo(
            f"{r.file[:31]:<32}{r.reference_m:>10}" + "".join(f"{r.computed_m[s]:>10}" for s in SIGMAS)
        )
    typer.echo("")
    for s in SIGMAS:
        typer.echo(f"Écart moyen σ={s} : " + ("n/a" if math.isnan(scores[s]) else f"{scores[s] * 100:.1f} %"))
    comparables = [s for s in SIGMAS if not math.isnan(scores[s])]
    if not comparables:
        typer.echo("Aucun σ comparable : D+ nul sur tous les fichiers.")
        raise typer.Exit(1)
    best = min(comparables, key=lambda s: scores[s])
    typer.echo(f"σ conseillé : {best}")
    typer.echo("Objectif : écart moyen ≤ 10 %")


@app.command("parcours-eval")
def parcours_eval(
    depart: list[str] = typer.Option([], "--depart", help="Départ à évaluer (défaut : tous)"),
    km: list[float] = typer.Option([], "--km", help="Distance de la boucle (défaut : 8, 12 et 21)"),
    relief: bool = typer.Option(
        False, "--relief", help="Comparer la génération par le relief à la recherche en cercle (40 min environ)"
    ),
):
    """Mesure les boucles générées avec et sans l'option points d'intérêt."""
    from coach.parcours.evaluation import EVAL_KM, EVAL_STARTS, evaluate, to_table
    from coach.parcours.zone import default_store

    if relief:
        if depart or km:
            raise typer.BadParameter("--relief ne se combine pas avec --depart ni --km")
        _parcours_eval_relief()
        return
    inconnus = [d for d in depart if d not in EVAL_STARTS]
    if inconnus:
        typer.echo(f"Départ inconnu : {', '.join(inconnus)}. Choix : {', '.join(EVAL_STARTS)}")
        raise typer.Exit(1)
    starts = {n: c for n, c in EVAL_STARTS.items() if not depart or n in depart}
    store = default_store()
    try:
        rows = evaluate(store, starts, tuple(km) or EVAL_KM, warn=lambda m: typer.echo(f"Attention : {m}"))
    finally:
        store.close()
    if not rows:
        typer.echo("Aucune proposition générée.")
        raise typer.Exit(1)
    typer.echo(to_table(rows))


def _parcours_eval_relief() -> None:
    """Résultats par cas au fil de l'eau, puis verdict ; code 1 si un critère bloquant manque."""
    from coach.parcours import evaluation, zone

    store = zone.default_store()
    try:
        results = evaluation.evaluate_relief(
            store,
            warn=lambda m: typer.echo(f"Attention : {m}", err=True),
            done=lambda r: typer.echo(evaluation.relief_line(r), err=True),
        )
    finally:
        store.close()
    criteria = evaluation.verdict(results)
    typer.echo(evaluation.relief_table(results))
    typer.echo("")
    typer.echo(evaluation.verdict_table(criteria))
    if any(c.blocking and not c.ok for c in criteria):
        raise typer.Exit(1)


@app.command("parcours-pack")
def parcours_pack(
    nom: str | None = typer.Argument(None, help="Nom du lieu, en minuscules (ex. nancy)"),
    centre: str | None = typer.Option(None, "--centre", help="Centre « lat,lon » (ex. 48.6921,6.1844)"),
    rayon_km: float | None = typer.Option(None, "--rayon-km", help="Demi-côté du carré couvert (km, 15 par défaut)"),
    spec: Path | None = typer.Option(None, "--spec", help="Fichier cartes/packs/<nom>.toml (remplace nom, --centre, --rayon-km)"),
    sortie: Path = typer.Option(Path("dist/cartes"), "--sortie", help="Dossier du zip et du catalogue"),
    travail: Path | None = typer.Option(None, "--travail", help="Cache de travail (reprise)"),
):
    """Construit un pack de cartes (zip + catalogue.json) à publier dans la release `cartes`."""
    from datetime import date

    if spec is not None:
        if nom is not None or centre is not None or rayon_km is not None:
            raise typer.BadParameter("--spec ne se combine pas avec le nom, --centre ni --rayon-km")
        from coach.parcours.pack_spec import load_spec

        try:
            ps = load_spec(spec)
        except ValueError as e:
            raise typer.BadParameter(str(e), param_hint="--spec")
        nom, lat, lon, rayon_km = ps.nom, ps.lat, ps.lon, ps.rayon_km
    else:
        if nom is None or centre is None:
            raise typer.BadParameter("indiquer --spec, ou bien le nom et --centre")
        try:
            lat_s, lon_s = centre.split(",")
            lat, lon = float(lat_s), float(lon_s)
        except ValueError:
            raise typer.BadParameter("format attendu : lat,lon", param_hint="--centre")
        rayon_km = 15.0 if rayon_km is None else rayon_km
    # Import tardif : httpx, numpy et Pillow ne se chargent que pour cette commande.
    from coach.parcours import packs, zone

    travail = travail or sortie / f".travail-{nom}"
    downloader = zone.HttpDownloader(pauses=zone.BUILD_PAUSES_S)
    try:
        info = packs.build_pack(
            nom, lat, lon, rayon_km, travail, sortie, downloader, date.today(),
            progress=lambda m: typer.echo(m),
        )
    finally:
        close = getattr(downloader, "close", None)
        if close is not None:
            close()
    try:
        publie = packs.fetch_catalogue(strict=True)
    except RuntimeError as e:
        typer.echo(f"{e}. Rien n'est écrit : le catalogue publié serait écrasé.")
        raise typer.Exit(1)
    catalogue = packs.merge_catalogue(publie, info)
    # Zip de la même ville qu'un nouvel id remplace : la CI le retire de la release.
    remplace = packs.replaced_file(publie, info)
    if remplace is not None:
        (sortie / "remplace.txt").write_text(remplace, encoding="utf-8")
    else:
        (sortie / "remplace.txt").unlink(missing_ok=True)
    (sortie / packs.CATALOGUE_FILE).write_text(
        json.dumps(catalogue, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    typer.echo(f"Pack : {sortie / info.fichier} ({info.taille / 1e6:.1f} Mo)")
    typer.echo(f"SHA-256 : {info.sha256}")
    typer.echo(f"Catalogue : {sortie / packs.CATALOGUE_FILE}")
    typer.echo("À joindre à la release `cartes` (marquée pre-release).")


@app.command("parcours-pack-check")
def parcours_pack_check(fichier: Path = typer.Argument(..., help="Fichier cartes/packs/<nom>.toml")):
    """Valide un fichier de pack proposé (format, nom, chevauchement avec le catalogue)."""
    from coach.parcours import packs
    from coach.parcours.pack_spec import check_spec, load_spec

    try:
        ps = load_spec(fichier)
    except ValueError as e:
        typer.echo(f"{fichier} : {e}")
        raise typer.Exit(1)
    try:
        catalogue = packs.parse_catalogue(packs.fetch_catalogue(strict=True))
    except RuntimeError as e:
        typer.echo(f"{fichier} : {e}. Chevauchement non vérifié.")
        raise typer.Exit(1)
    problemes = check_spec(ps, fichier, catalogue)
    for p in problemes:
        typer.echo(f"{fichier} : {p}")
    if problemes:
        raise typer.Exit(1)
    typer.echo(f"{fichier} : OK")


REPO = "romigour/CoachCloclo"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"


def latest_wheel_url() -> str:
    """URL de la wheel de la dernière release GitHub (le front y est déjà compilé)."""
    with urllib.request.urlopen(RELEASES_API, timeout=30) as resp:
        release = json.load(resp)
    for asset in release.get("assets", []):
        if asset.get("name", "").endswith(".whl"):
            return asset["browser_download_url"]
    raise RuntimeError(f"Aucune wheel dans la dernière release de {REPO}")


@app.command()
def update():
    """Met à jour CoachCloclo depuis la dernière release GitHub."""
    uv = shutil.which("uv")
    if uv is None:
        typer.echo("uv est introuvable. Installe-le (https://docs.astral.sh/uv/) "
                   "puis relance le script d'installation.")
        raise typer.Exit(1)
    try:
        url = latest_wheel_url()
    except (OSError, RuntimeError, ValueError) as e:
        typer.echo(f"Impossible de trouver la dernière version : {e}")
        raise typer.Exit(1) from e
    install = [uv, "tool", "install", "--force", "--python", "3.12", url]
    if sys.platform != "win32":
        result = subprocess.run(install)
        if result.returncode != 0:
            raise typer.Exit(result.returncode)
        return
    # Windows : un exécutable en cours d'exécution ne peut pas être supprimé. uv efface le
    # venv avant de le recréer et le laisserait à moitié vide (« No module named 'coach' »).
    others = running_coach_processes()
    if others:
        typer.echo("CoachCloclo tourne encore et bloque la mise à jour :")
        for pid, cmd in others:
            typer.echo(f"  PID {pid} : {cmd}")
        typer.echo("Arrête-le (Ctrl+C dans sa fenêtre, ou Stop-Process -Id <PID>) "
                   "puis relance coach update.")
        raise typer.Exit(1)
    update_after_exit(install)
    typer.echo("La mise à jour se poursuit dans une nouvelle fenêtre.")


def running_coach_processes() -> list[tuple[int, str]]:
    """Autres processus lancés avec le Python de l'outil (Windows), hors celui-ci et son
    parent (le python.exe d'un venv uv n'est qu'un lanceur du Python de base)."""
    mine = {os.getpid(), os.getppid()}
    script = ("Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq $env:COACH_PYTHON } "
              "| ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                         text=True, env={**os.environ, "COACH_PYTHON": sys.executable}).stdout
    procs = []
    for line in out.splitlines():
        pid, _, cmd = line.partition("\t")
        if pid.strip().isdigit() and int(pid) not in mine:
            procs.append((int(pid), cmd.strip()))
    return procs


def update_after_exit(install: list[str]) -> None:
    """Lance l'installation dans une nouvelle console, une fois ce processus terminé."""
    script = (f"Wait-Process -Id {os.getpid()},{os.getppid()} -ErrorAction SilentlyContinue; "
              "$a = $env:COACH_INSTALL -split \"`n\"; & $a[0] $a[1..($a.Length - 1)]; "
              "if ($LASTEXITCODE -eq 0) { Write-Host 'Mise à jour terminée.' } "
              "else { Write-Host \"Échec de la mise à jour (code $LASTEXITCODE).\" }; "
              "Read-Host 'Entrée pour fermer'")
    subprocess.Popen(["powershell", "-NoProfile", "-Command", script],
                     env={**os.environ, "COACH_INSTALL": "\n".join(install)},
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
