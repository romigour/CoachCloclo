# Packs de cartes préchargés : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Une installation qui génère autour de Nancy télécharge un pack de cartes
depuis une release GitHub, au lieu de dépendre d'Overpass. Overpass devient aussi plus
patient.

**Architecture :**
- Un nouveau module `coach/parcours/packs.py` sait :
  - construire un pack, qui est un zip d'un extrait du cache de zone au même format ;
  - lire le catalogue de la release `cartes` ;
  - télécharger et vérifier un pack, puis l'installer dans le cache.
- `ZoneStore.load` demande les packs avant d'appeler Overpass pour les carreaux
  manquants.
- `HttpDownloader` gagne un troisième serveur et des tours de réessai avec pause.

**Tech Stack :** Python 3.13, httpx, zipfile, hashlib, typer, pytest. Tests avec
`httpx.MockTransport` et des téléchargeurs factices, jamais de réseau sauf `live`.

**Spec :** `docs/superpowers/specs/2026-12-01-packs-cartes-design.md`

## Global Constraints

- **Dépôt :** `os.environ.get("COACH_UPDATE_REPO") or "romigour/CoachCloclo"`.
- **URL des fichiers :**
  `https://github.com/{repo}/releases/download/cartes/{fichier}`, release au tag fixe
  `cartes`, marquée pre-release.
- **Catalogue :** `version: 1`. Champs d'un pack : `id`, `nom`, `bbox` (`[sud, ouest,
  nord, est]`), `fichier`, `taille` (octets), `sha256` (hex minuscule), `cree_le`
  (`AAAA-MM-JJ`).
- **Attribution :**
  `"© contributeurs OpenStreetMap (ODbL), altitude Tilezen/Mapzen Terrarium"`. Elle va
  dans le catalogue et dans `manifest.json`.
- **Contenu d'un zip :** `manifest.json`, `osm/<i>_<j>.json.gz` (document du cache avec
  `"pack": "<id>"` en plus), `elevation/13/<x>/<y>.png` ou `.none`. Rien d'autre.
- **Données d'un pack :** jamais périmées, jamais retéléchargées par Overpass.
- **Copie locale du catalogue :** relue sur GitHub après 24 h.
- **Overpass dans l'application :**
  - serveurs, dans cet ordre : `https://overpass-api.de/api/interpreter`,
    `https://maps.mail.ru/osm/tools/overpass/api/interpreter`,
    `https://overpass.kumi.systems/api/interpreter` ;
  - pauses entre les tours : `(10.0, 20.0)`.
- **Overpass dans la commande de construction :** pauses
  `(30.0, 60.0, 120.0, 240.0, 300.0, 300.0, 300.0)`.
- **Message de pause :** `f"Serveur de cartes saturé, nouvel essai dans {n} s"`, avec `n`
  entier.
- **Message de téléchargement d'un pack :**
  `f"Téléchargement des cartes de {nom} ({reçus} / {total} Mo)"`. Les Mo sont arrondis à
  l'entier.
- **Imports :** aucun import lourd au démarrage. `test_httpx_not_loaded_at_startup` et
  `test_numpy_not_loaded_at_startup` (ou équivalents) doivent rester verts.
  `coach/cli.py` importe `coach.parcours.*` à l'intérieur de la commande.
- **Dépôt Git :** aucune donnée de carte commitée. `dist/` est déjà ignoré.
- **Messages et textes utilisateur :** en français.

## Review Focus

1. **Pack téléchargé mais corrompu** (SHA-256 faux, zip tronqué) : rien n'est installé,
   le fichier temporaire est supprimé, la génération continue via Overpass et le pack
   sera retenté. Tâche 3, `test_bad_sha_not_installed_falls_back`.
2. **Archive avec un chemin inattendu** (`../x`, `osm/../../x`, chemin absolu, fichier
   hors liste) : l'archive est entièrement refusée et rien n'est écrit. Tâche 3,
   `test_zip_slip_rejected`.
3. **GitHub injoignable et pas de catalogue local** : la génération se comporte
   exactement comme aujourd'hui, Overpass puis le message actuel. Aucune exception de
   pack ne remonte. Tâche 3, `test_github_down_no_catalogue_uses_overpass`.
4. **Annulation pendant le téléchargement du pack** : `JobCancelled` remonte, rien n'est
   installé et aucun fichier temporaire ne reste. Tâche 3,
   `test_cancel_during_pack_download`.
5. **Ancien carreau du cache (plus de 90 jours) dans la zone d'un pack non installé** :
   le pack est installé et remplace ce carreau, sans appel Overpass. Tâche 3,
   `test_stale_tile_replaced_by_pack`.

---

### Task 1 : Overpass plus patient

**Files:**
- Modify: `coach/parcours/zone.py` (constantes `OVERPASS_*`, `Downloader`,
  `HttpDownloader.__init__` et `overpass`, appel dans `ZoneStore._fetch_osm` et `load`)
- Test: `tests/parcours/test_zone.py`. Adapter `FakeDownloader.overpass` et ses
  sous-classes pour qu'elles acceptent `progress=None`.

**Interfaces:**
- Produces:
  - `OVERPASS_URLS: tuple[str, ...]` (3 serveurs, dans l'ordre fixé) ;
  - `APP_PAUSES_S = (10.0, 20.0)` ;
  - `HttpDownloader(transport=None, overpass_urls=OVERPASS_URLS, pauses=APP_PAUSES_S, sleep=time.sleep)` ;
  - `Downloader.overpass(query, cancelled=None, progress=None) -> dict`. `progress`
    reçoit le message de pause.
  - Les tâches 2 et 4 construisent `HttpDownloader(pauses=BUILD_PAUSES_S)` avec
    `BUILD_PAUSES_S = (30.0, 60.0, 120.0, 240.0, 300.0, 300.0, 300.0)`, défini ici.

- [ ] **Étape 1 : écrire les tests qui échouent.** Toutes les pauses passent par un
  `sleep` factice qui enregistre ses durées.
  - `test_overpass_three_servers_in_order` : avec un transport qui répond 504 partout et
    `pauses=()`, les URL appelées sont exactement `OVERPASS_URLS`, et `ZoneUnavailable`
    porte le message `SATURE`.
  - `test_overpass_retries_rounds_with_pauses` :
    - les 2 premiers tours répondent 504 partout, puis le serveur principal répond 200 ;
    - résultat : le payload ;
    - `sleep` est appelé avec `[10.0, 20.0]` ;
    - `progress` reçoit `"Serveur de cartes saturé, nouvel essai dans 10 s"` puis
      `"… dans 20 s"`.
  - `test_overpass_gives_up_after_last_round` : 504 partout, et
    `3 * len(OVERPASS_URLS)` requêtes au total.
  - `test_overpass_cancel_during_pause` : `cancelled()` devient vrai pendant la pause,
    donc `JobCancelled`. La pause est découpée en attentes de 1 s au plus, qui consultent
    `cancelled`.
  - `test_overpass_no_connection_no_retry` : `ConnectError` partout donne `HORS_LIGNE`
    sans aucune pause (inutile d'attendre hors ligne).
  - Les tests existants `test_overpass_*` restent valides. Leur passer `pauses=()` là où
    ils comptent les appels.

- [ ] **Étape 2 :** `uv run pytest tests/parcours/test_zone.py -q`. Résultat attendu :
  les nouveaux tests échouent.

- [ ] **Étape 3 : implémenter.**
  - Un tour essaie chaque serveur une fois, avec les règles actuelles de repli.
  - Si aucun ne réussit et que la cause n'est pas « hors ligne » :
    - attendre `pauses[k]`, en appelant `progress(message)` avant ;
    - refaire un tour.
  - `ZoneStore._fetch_osm` reçoit le `progress` de `load` et le transmet.

- [ ] **Étape 4 :** `uv run pytest tests/parcours -q`. Résultat attendu : tout passe.

- [ ] **Étape 5 : commit.** `feat(parcours): Overpass plus patient (3 serveurs, tours de réessai)`

---

### Task 2 : Construire un pack (format, commande CLI, README)

**Files:**
- Create: `coach/parcours/packs.py` (partie construction)
- Modify:
  - `coach/parcours/zone.py` : extraire
    `elevation_keys(bbox) -> list[tuple[int, int]]`, c'est-à-dire les tuiles de la bbox
    plus une de marge. `elevation_tiles` l'utilise.
  - `coach/cli.py` : commande `parcours-pack`.
  - `README.md` : section « Parcours », sous-section « Packs de cartes ».
- Test: `tests/parcours/test_packs.py`, `tests/test_cli.py` (ou le fichier de tests CLI
  existant)

**Interfaces:**
- Consumes: `ZoneStore`, `carreaux`, `dlat_km`, `dlon_km`, `elevation_keys`,
  `HttpDownloader`, `BUILD_PAUSES_S` (Tâche 1).
- Produces (dans `packs.py`) :
  - `ATTRIBUTION: str` ;
  - `PACK_RELEASE_TAG = "cartes"` ;
  - `pack_repo() -> str` (Global Constraints) et `pack_url(fichier: str) -> str` ;
  - `@dataclass(frozen=True) class PackInfo: id: str; nom: str; bbox: tuple[float, float, float, float]; fichier: str; taille: int; sha256: str; cree_le: str` ;
  - `PackInfo.to_json() -> dict` et `PackInfo.from_json(d: dict) -> PackInfo`.
    `from_json` lève `ValueError` sur un champ manquant ou mal typé.
  - `pack_bbox(lat: float, lon: float, rayon_km: float) -> Bbox` ;
  - `pack_members(bbox) -> list[str]` : chemins attendus dans le zip, hors
    `manifest.json`. Il y a un `osm/<i>_<j>.json.gz` par carreau, et
    `elevation/13/<x>/<y>.png` ou `.none` selon ce qui existe dans le cache de travail.
  - `build_pack(nom: str, lat: float, lon: float, rayon_km: float, travail: Path, sortie: Path, downloader: Downloader, today: date, progress=None) -> PackInfo` ;
  - `merge_catalogue(existing: dict | None, info: PackInfo) -> dict` : remplace l'entrée
    de même `nom`.

- [ ] **Étape 1 : écrire les tests qui échouent** (`FakeDownloader` de `test_zone.py`,
  à importer ou dupliquer dans `factories.py`).
  - `test_pack_bbox_nancy` : `pack_bbox(48.6921, 6.1844, 15)` arrondi à 3 décimales
    vaut `(48.557, 5.980, 48.827, 6.389)`.
  - `test_build_pack_contents` : sur une petite bbox (rayon 3 km) :
    - les noms du zip sont exactement `{"manifest.json"} | set(pack_members(bbox))` ;
    - chaque doc OSM porte `"pack": info.id` et son `payload` d'origine ;
    - `info.id == f"{nom}-{today:%Y-%m}"` et `info.fichier == info.id + ".zip"` ;
    - `info.taille` et `info.sha256` correspondent au fichier écrit ;
    - le manifeste contient `id`, `nom`, `bbox`, `cree_le`, `attribution == ATTRIBUTION`,
      `fichiers`.
  - `test_build_pack_resumes` : un deuxième appel avec le même `travail` ne fait aucun
    appel Overpass ni de tuile.
  - `test_merge_catalogue_replaces_same_nom` : l'ancienne entrée « Nancy » est remplacée,
    une autre est conservée, `version == 1` et `attribution == ATTRIBUTION`. `None`
    donne un catalogue neuf.
  - `test_cli_parcours_pack` (CliRunner) :
    - avec un téléchargeur factice injecté par monkeypatch, la commande écrit
      `<sortie>/<id>.zip` et `<sortie>/catalogue.json` ;
    - elle affiche la taille en Mo et le SHA-256 ;
    - `--centre` mal formé donne un code de sortie 2.

- [ ] **Étape 2 :** `uv run pytest tests/parcours/test_packs.py -q`. Résultat attendu :
  échec.

- [ ] **Étape 3 : implémenter.**
  - `build_pack` utilise `ZoneStore(travail, downloader).load(bbox, progress)` : le
    cache de travail se remplit et la reprise est automatique.
  - Ensuite, le zip est écrit dans un fichier temporaire de `sortie` puis renommé, en
    mode `ZIP_STORED` puisque les fichiers sont déjà compressés.
  - Commande :
    `coach parcours-pack NOM --centre LAT,LON --rayon-km 15 --sortie dist/cartes [--travail DIR]`.
    - `--travail` vaut par défaut `<sortie>/.travail-<nom>`.
    - Le téléchargeur est `HttpDownloader(pauses=BUILD_PAUSES_S)`.
    - Le catalogue existant est lu depuis `pack_url("catalogue.json")` (GET httpx simple), en prenant 404 ou une
      erreur réseau comme « aucun ». Puis la commande appelle `merge_catalogue` et écrit
      le résultat.
    - La progression s'affiche sur la console.
  - **README :** décrire la commande, puis la publication manuelle :
    - créer la release `cartes` **en cochant « Set as a pre-release »** ;
    - y joindre le zip et `catalogue.json` (ou
      `gh release upload cartes <fichiers> --clobber`) ;
    - avertir que, sans pre-release, la release deviendrait « latest » et casserait les
      mises à jour.

- [ ] **Étape 4 :** `uv run pytest tests/parcours tests/test_cli.py -q`, puis le test
  des imports au démarrage. Résultat attendu : tout passe.

- [ ] **Étape 5 : commit.** `feat(parcours): construction des packs de cartes (coach parcours-pack)`

---

### Task 3 : Utiliser les packs dans l'application

**Files:**
- Modify:
  - `coach/parcours/packs.py` : partie catalogue, téléchargement et installation ;
  - `coach/parcours/zone.py` : `ZoneStore.__init__(…, packs=None)`, `_read_osm` (frais
    si `"pack"`), `load`, `default_store`.
- Test: `tests/parcours/test_packs.py`, `tests/parcours/test_zone.py`

**Interfaces:**
- Consumes: `PackInfo`, `pack_repo`, `pack_url`, `carreaux`, `_write_atomic`,
  `_verrou`, `_Tenu` (Tâches 1 et 2).
- Produces:
  - `class PackSource(Protocol)` :
    - `catalogue() -> bytes | None` : `None` si la release ou le fichier est absent
      (404) ;
    - `download(fichier: str, dest: Path, on_bytes: Callable[[int, int], None], cancelled: Callable[[], bool]) -> None`.
      Il lève `JobCancelled`, ou `OSError` / `httpx.HTTPError` en cas d'échec.
  - `class HttpPackSource(PackSource)` : httpx, `follow_redirects=True`, lecture en flux
    par blocs de 64 Kio, annulation consultée à chaque bloc.
  - `class Packs` :
    - constructeur : `Packs(root: Path, source: PackSource, now=_utc_now)` ;
    - `ensure_for(tiles: list[tuple[int, int]], progress=None, cancelled=lambda: False) -> bool` :
      installe chaque pack du catalogue, non installé, qui couvre au moins une des
      `tiles`. Renvoie `True` si quelque chose a été installé. Ne lève que
      `JobCancelled` : toute autre erreur est journalisée (`logging.getLogger(__name__)`)
      et donne `False` pour ce pack.
  - Fichiers locaux :
    - `root/packs/catalogue.json`, avec le contenu brut et l'heure de lecture dans
      `{"fetched_at", "catalogue"}` ;
    - `root/packs/installes.json`, une liste d'ids.

- [ ] **Étape 1 : écrire les tests qui échouent.** Ils utilisent une `FakePackSource`
  qui sert un catalogue et des zips construits avec `build_pack` (Tâche 2), compte les
  appels et peut échouer ou annuler à la demande.
  - `test_pack_installed_then_no_overpass` : `ZoneStore(root, FakeDownloader(), packs=…).load(bbox_dans_pack)`.
    - `downloader.overpass_calls == 0` et `tile_calls == 0` ;
    - l'id est dans `installes.json` ;
    - un second `load` ne retélécharge pas le pack.
  - `test_pack_tiles_never_stale` : avec une horloge à +400 jours, aucun appel Overpass.
  - `test_stale_tile_replaced_by_pack` (Review Focus 5).
  - `test_bad_sha_not_installed_falls_back` (Review Focus 1) :
    - Overpass est appelé ;
    - le pack ne figure pas dans `installes.json` ;
    - aucun fichier `.tmp-*` ne reste sous `root` ;
    - à la génération suivante, avec un bon pack, il est installé.
  - `test_zip_slip_rejected` (Review Focus 2) : on teste `../evil`, `osm/../../evil`,
    `/abs` et `autre.txt`. Rien n'est écrit hors de la liste et rien n'est installé.
  - `test_github_down_no_catalogue_uses_overpass` (Review Focus 3) : avec
    `catalogue()` qui lève `httpx.ConnectError` et sans copie locale, le comportement et
    l'erreur sont identiques à `packs=None`.
  - `test_catalogue_cached_24h` : à +1 h, la source n'est pas relue ; à +25 h, elle
    l'est ; si elle échoue à +25 h, la copie locale est utilisée.
  - `test_cancel_during_pack_download` (Review Focus 4).
  - `test_pack_progress_message` : la progression reçoit
    `"Téléchargement des cartes de Nancy (0 / 1 Mo)"`, puis une valeur finale égale au
    total.
  - `test_tiles_outside_pack_still_overpass` : pour une bbox qui déborde du pack, seuls
    les carreaux hors pack passent par Overpass.
  - `test_unknown_catalogue_version_ignored` : `version: 2` signifie « aucun pack », sans
    exception.
  - `test_default_store_has_packs` : `default_store().packs` est un `Packs` dont la
    source vise `pack_repo()`. `COACH_UPDATE_REPO` le change (monkeypatch).

- [ ] **Étape 2 :** `uv run pytest tests/parcours/test_packs.py tests/parcours/test_zone.py -q`.
  Résultat attendu : échec.

- [ ] **Étape 3 : implémenter.**
  - **Dans `load`**, une fois `manquants` calculé (carreaux absents ou périmés) :
    - si `self.packs` existe et que `manquants` n'est pas vide, appeler
      `self.packs.ensure_for(manquants, progress, cancelled)` ;
    - s'il renvoie `True`, relire ces carreaux depuis le cache et recalculer
      `manquants` ;
    - la suite ne change pas.
  - **Dans `elevation_tiles`**, rien ne change : les tuiles du pack sont déjà en cache.
  - **Installation :**
    1. Télécharger dans `root/packs/.tmp-<id>.zip`.
    2. Vérifier la taille et le SHA-256.
    3. Ouvrir le zip et valider **tous** les noms avant d'écrire quoi que ce soit, avec
       l'expression
       `^(manifest\.json|osm/-?\d+_-?\d+\.json\.gz|elevation/13/\d+/\d+\.(png|none))$`.
    4. Écrire chaque fichier avec `_write_atomic`, sous `_Tenu(_verrou(dest), cancelled)`.
    5. Ajouter l'id à `installes.json`.
    6. Supprimer le temporaire dans un `finally`.
  - **Verrou par pack :** utiliser `_verrou(root/"packs"/id)` pour que deux générations
    simultanées n'installent qu'une fois. La seconde relit `installes.json` après
    l'attente.
  - **`default_store()`** devient
    `ZoneStore(root, HttpDownloader(), packs=Packs(root, HttpPackSource(pack_repo())))`.
  - **`ZoneStore.close()`** ferme aussi la source des packs.

- [ ] **Étape 4 :** `uv run pytest tests -q --ignore=tests/desktop`. Résultat attendu :
  tout passe, y compris les tests d'imports au démarrage.

- [ ] **Étape 5 : commit.** `feat(parcours): téléchargement et installation des packs de cartes`

---

### Task 4 : Construire le vrai pack Nancy (contrôleur, pas de commit de données)

- [ ] **Étape 1 :** lancer la commande en arrière-plan, car elle peut durer longtemps si
  Overpass est saturé.

```powershell
uv run coach parcours-pack nancy --centre 48.6921,6.1844 --rayon-km 15 --sortie dist/cartes
```

Résultat attendu :
- `dist/cartes/nancy-2026-12.zip`, d'environ 40 à 60 Mo ;
- `dist/cartes/catalogue.json` avec une entrée « Nancy » ;
- la taille et le SHA-256 affichés.

- [ ] **Étape 2 : vérification locale sans publier.** Lancer l'application avec
  `COACH_UPDATE_REPO` pointant vers un faux dépôt, plus un petit serveur local qui sert
  `dist/cartes`. Ou, plus simple, appeler directement `Packs(...).ensure_for` en Python
  avec une `PackSource` qui lit `dist/cartes`, sur un cache neuf. Puis générer une boucle
  de 10 km au départ de Nancy.
  - Résultat attendu : 0 appel Overpass et des propositions conformes.

- [ ] **Étape 3 :** demander à l'utilisateur l'autorisation de publier.
  - Publication : release `cartes` en **pre-release**, avec le zip et `catalogue.json`.
  - Tant qu'il n'a pas dit oui, rien n'est publié.
