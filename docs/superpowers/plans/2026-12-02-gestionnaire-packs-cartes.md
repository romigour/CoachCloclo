# Gestionnaire de packs de cartes — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** depuis Options de l'écran Parcours, une page « Packs de cartes » pour voir les packs installés, installer ceux de la release `cartes`, en supprimer du poste, en construire un nouveau et le proposer par une PR déclarative qui fait construire et publier le pack par la CI.

**Architecture :** `coach/parcours/packs.py` gagne l'état local (fiches des packs installés, packs refusés, packs construits ici), l'installation et la suppression explicites. Un service `coach/services/packs.py` fait tourner une opération longue à la fois (installation ou construction) dans un thread, comme `ParcoursRunner`, et partage avec lui le compteur d'activité qui protège « Vider le cache ». Côté dépôt, un fichier `cartes/packs/<nom>.toml` par pack ; un workflow valide les PR et, après fusion, construit le pack et l'attache à la release `cartes`.

**Tech stack :** Python 3 / FastAPI / pytest ; Svelte 5 + Leaflet + vitest/testing-library ; GitHub Actions + `gh`.

**Spec :** maquette « Gestionnaire de packs de cartes » (https://claude.ai/artifact/N6xYgMJyhiFHLrbkPRcdzc) et les décisions ci-dessous.

## Décisions (tenant lieu de spec)

- Page atteinte par un nouveau bouton « Packs de cartes… » du menu Options de Parcours ; adresse `#/parcours/packs` ; trois onglets **Installés**, **Disponibles**, **Mes packs** ; bouton « Créer un pack » qui ouvre le formulaire dans l'onglet Mes packs.
- Statuts d'un pack : `installed` (à jour), `update` (installé, le catalogue a un autre `id` pour le même `nom` avec `cree_le` plus récent), `available` (au catalogue, pas installé), `local` (construit sur ce poste, aucun pack de même `nom` au catalogue), `published` (construit ici et un pack de même `nom` est au catalogue).
- Supprimer retire du cache les carreaux OSM dont `"pack" == id` et les tuiles d'altitude de l'emprise qui ne sont dans l'emprise d'aucun autre pack installé, puis l'`id` de `installes.json`. Case « Ne plus l'installer automatiquement » : le `nom` va dans `packs/refuses.json` ; `ensure_for` saute ces noms ; installer à la main retire le nom de la liste.
- Construire : `nom` `[a-z0-9][a-z0-9-]{1,39}`, centre lat/lon, côté du carré 20, 30, 40 ou 60 km (`rayon_km` = côté / 2). Le cache de l'app sert de cache de travail (pas de second téléchargement de ce qui y est déjà), avec le téléchargeur ordinaire (pauses par défaut). Le zip va dans `packs/locaux/<id>.zip`, puis il est installé comme un pack du catalogue.
- Taille estimée affichée : `0.0264 Mo/km²` × côté² (Nancy : 23,8 Mo pour 30 × 30 km), libellée « ≈ ».
- Proposer = ouvrir dans le navigateur `https://github.com/<repo>/new/master?filename=cartes/packs/<nom>.toml&value=<toml>&message=<msg>` (GitHub crée la copie du dépôt et la PR pour un non-contributeur). Contenu exact :
  ```toml
  nom = "epinal"
  centre = [48.1724, 6.4496]
  rayon_km = 15
  ```
  Message : `Pack de cartes : <Nom affiché>`. Pas de suivi de la PR dans l'app : le statut passe à `published` dès que le catalogue a ce `nom`.
- CI : PR touchant `cartes/packs/**` → `coach parcours-pack-check` sur les fichiers modifiés (forme, nom = nom du fichier, emprise ≤ 2° de côté, aucun pack d'un autre `nom` au catalogue dont l'emprise chevauche). Push sur `master` touchant `cartes/packs/**` → pour chaque fichier ajouté ou modifié, `coach parcours-pack --spec <fichier>` puis `gh release upload cartes <zip> catalogue.json --clobber`.

## Global Constraints

- Textes de l'interface en français, tutoiement, comme le reste de l'app.
- Aucune nouvelle dépendance Python ni npm (`tomllib` est dans la bibliothèque standard).
- La page n'existe pas en lecture seule (`READONLY`) : comme `parcours`, la route n'est déclarée que hors lecture seule.
- Leaflet ne se charge que par import dynamique (comme `RouteMap.svelte`), stubé dans les tests.
- Toute écriture dans le cache passe par `_write_atomic` / `_Tenu(_verrou(...))` de `zone.py`.
- Erreurs métier = `ParcoursError` (message français) ; l'API les traduit déjà.
- Commits en français, préfixes `feat(packs):`, `test(packs):`, `ci(cartes):`.

## Review Focus

1. **Supprimer un pack dont les carreaux ont été rafraîchis par Overpass depuis** (doc OSM sans `"pack"`) : ces carreaux appartiennent au cache ordinaire et restent. → test `test_remove_keeps_tiles_not_from_pack` (Task 1).
2. **Deux packs installés qui se chevauchent** : supprimer l'un ne retire pas les tuiles d'altitude de l'autre. → `test_remove_keeps_elevation_shared_with_other_pack` (Task 1).
3. **Pack installé avant cette version** (pas de fiche locale `packs/fiches/<id>.json`) : il apparaît quand même (emprise lue au catalogue) et se supprime ; absent du catalogue aussi, il s'affiche « Pack <id> » sans carte et la suppression ne retire que son id du registre. → `test_installed_without_fiche_uses_catalogue` et `test_remove_legacy_unknown_pack` (Task 1).
4. **Vider le cache, ou supprimer un pack, pendant une installation ou une construction** : refusé avec `MSG_EN_COURS`. → `test_clear_cache_refused_while_pack_job` (Task 2).
5. **GitHub injoignable** sur la page : la page s'affiche avec les packs installés et un catalogue vide ou ancien, et l'heure de lecture du catalogue. → `test_view_without_catalogue` (Task 2) et `shows installed packs when catalogue is empty` (Task 5).

---

### Task 1 : état local des packs (fiches, suppression, refus, installation explicite)

**Files :**
- Modify : `coach/parcours/packs.py`
- Test : `tests/parcours/test_packs.py`

**Interfaces :**
- Produces :
  - `Packs.catalogue(force: bool = False) -> list[PackInfo]` (force : ignore la copie de moins de 24 h).
  - `Packs.catalogue_fetched_at() -> datetime | None`.
  - `Packs.fiches() -> dict[str, PackInfo]` : packs installés connus (fiche locale `packs/fiches/<id>.json`, sinon entrée du catalogue local) ; clé = id.
  - `Packs.install(info: PackInfo, progress, cancelled) -> None` : installation explicite (verrou par id, retire `info.nom` de `refuses.json`, écrit la fiche).
  - `Packs.install_zip(info: PackInfo, zip_path: Path, cancelled) -> None` : installe un zip déjà présent (vérifie taille et SHA-256 comme `_install`) ; `_install` télécharge puis l'appelle.
  - `Packs.remove(pack_id: str, refuser: bool = False) -> None`.
  - `Packs.refused() -> set[str]` (noms).
  - `ensure_for` saute les packs dont `nom` est dans `refused()`.

- [ ] **Step 1 : tests en échec** dans `tests/parcours/test_packs.py`, en réutilisant `FakePackSource` et `_build` :
  - `test_install_writes_fiche` : après `ensure_for`, `packs.fiches()[info.id] == info` et `(root/"packs"/"fiches"/f"{info.id}.json")` existe.
  - `test_remove_deletes_pack_tiles_and_registry` : après `remove(info.id)`, aucun `osm/*.json.gz` de `carreaux(info.bbox)` n'existe, aucune tuile `elevation/13/...` de `elevation_keys(info.bbox)`, `info.id not in packs.installed()`, fiche absente.
  - `test_remove_keeps_tiles_not_from_pack` : réécrire un carreau de l'emprise sans clé `"pack"` avant `remove` → il existe encore après.
  - `test_remove_keeps_elevation_shared_with_other_pack` : deux packs dont les emprises se chevauchent, installés ; `remove` du premier → les tuiles de `elevation_keys` du second existent toutes.
  - `test_remove_refuser_blocks_auto_install` : `remove(id, refuser=True)` → `"Nancy" in packs.refused()` et un `ensure_for` sur ses carreaux renvoie `False` sans téléchargement (`source.downloads == []`).
  - `test_install_clears_refusal` : après refus, `install(info, None, lambda: False)` → installé et `refused() == set()`.
  - `test_installed_without_fiche_uses_catalogue` : `installes.json` écrit à la main avec l'id du catalogue, pas de fiche → `fiches()[id].bbox == info.bbox`.
  - `test_remove_legacy_unknown_pack` : id inconnu partout dans `installes.json` → `remove(id)` le retire du registre, ne touche pas au cache.
  - `test_remove_unknown_id_raises` : id non installé → `ParcoursError`.
  - `test_catalogue_force_refetches` : copie locale fraîche, `catalogue(force=True)` rappelle `source.catalogue()`.
- [ ] **Step 2 :** `uv run pytest tests/parcours/test_packs.py -q` → les nouveaux tests échouent (attributs manquants).
- [ ] **Step 3 : implémenter** dans `packs.py`. Fichiers sous `root/packs/` : `fiches/<id>.json` (`PackInfo.to_json()`), `refuses.json` (liste de noms triée), tous écrits par `_write_atomic` sous le verrou du registre. Pour `remove` : prendre `_Tenu(_verrou(self._dir / pack_id), …)` ; carreaux OSM = `carreaux(bbox)` dont le doc gz a `pack == pack_id` (illisible → laissé) ; tuiles d'altitude = `elevation_keys(bbox)` moins l'union des `elevation_keys` des autres fiches installées, en `.png` et `.none` ; `missing_ok=True` partout. `ParcoursError` vient de `coach.parcours.models`.
- [ ] **Step 4 :** `uv run pytest tests/parcours -q` → tout passe.
- [ ] **Step 5 :** commit `feat(packs): suppression, refus et installation explicite des packs`.

### Task 2 : service des packs et routes API

**Files :**
- Create : `coach/services/packs.py`
- Modify : `coach/services/parcours.py` (compteur d'activité partagé), `coach/api/app.py` (routes, après `parcours_clear_cache`)
- Test : `tests/services/test_packs_service.py`, `tests/api/test_parcours_api.py`

**Interfaces :**
- Consumes : Task 1.
- Produces :
  - `ParcoursRunner.busy() -> bool` et `ParcoursRunner.hold()` (context manager qui incrémente puis décrémente `_active` sous `_lock`).
  - `class PacksService(runner: ParcoursRunner, packs_factory: Callable[[], Packs] = default_packs, downloader_factory: Callable[[], Downloader] = HttpDownloader, today: Callable[[], date] = date.today)` :
    - `view(refresh: bool = False) -> dict` : `{"packs": [PackView…], "catalogue_at": iso | None, "job": PackJob | None}`.
    - `start_install(pack_id: str) -> str`, `start_build(req: BuildRequest) -> str` (id du job ; `ParcoursError(MSG_EN_COURS)` si un job de packs tourne).
    - `job() -> PackJob | None`, `cancel() -> None`.
    - `remove(pack_id: str, refuser: bool) -> None` (refusé si `runner.busy()`).
    - `proposal(pack_id: str) -> dict` : `{"url": str, "toml": str}`.
  - `PackView` (dict JSON) : `id, nom, bbox: [s,w,n,e], centre: [lat, lon], cote_km: int, taille: int, cree_le: str, status: "installed"|"update"|"available"|"local"|"published", refuse: bool`.
  - `PackJob` (dataclass) : `id, kind: "install"|"build", pack_nom: str, status: "running"|"done"|"error"|"cancelled", detail: str | None, error: str | None`.
  - `BuildRequest` (pydantic, dans `coach/parcours/models.py`) : `nom: str` (motif `^[a-z0-9][a-z0-9-]{1,39}$`), `lat: float` (−85..85), `lon: float` (−180..180), `cote_km: Literal[20, 30, 40, 60]`.
  - `default_packs()` dans `coach/parcours/zone.py` (le `Packs` de `default_store`, réutilisé par lui).
  - `packs/locaux.json` : liste de `{"info": PackInfo.to_json(), "centre": [lat, lon], "rayon_km": float}`.
  - `proposal_url(nom, lat, lon, rayon_km, nom_affiche, repo) -> str` et `spec_toml(nom, lat, lon, rayon_km) -> str` dans `coach/parcours/packs.py` (lat/lon arrondis à 4 décimales, rayon sans `.0` s'il est entier).
- Routes (préfixe `/api`) : `GET /parcours/packs?refresh=1`, `POST /parcours/packs/{id}/install` (202 `{id}`), `DELETE /parcours/packs/{id}?refuser=1`, `POST /parcours/packs/build` (202 `{id}`), `GET /parcours/packs/job` (404 sans job), `DELETE /parcours/packs/job`, `GET /parcours/packs/{id}/proposal`. `create_app` reçoit `packs_service=None`, créé à la demande comme `parcours()`.

- [ ] **Step 1 : tests du service en échec** (`tests/services/test_packs_service.py`, `Packs` réel sur `tmp_path` avec `FakePackSource`, `FakeDownloader`, jobs attendus par une boucle courte sur `job().status`) :
  - `test_view_statuses` : catalogue {Nancy nancy-2026-12, Metz metz-2026-12}, installés {nancy-2026-12, metz-2026-06 (fiche)} → Nancy `installed`, Metz `update` (une seule entrée par nom, celle de l'installé), aucun `available` en double.
  - `test_view_without_catalogue` : `source.catalogue` lève → `view()` liste les installés, `catalogue_at is None`.
  - `test_build_then_local_then_published` : `start_build(BuildRequest(nom="epinal", lat=48.1724, lon=6.4496, cote_km=20))` → job `done`, pack `epinal-<aaaa-mm>` installé, vue `status == "local"`, `cote_km == 20` ; puis catalogue contenant `nom="Epinal"` → `published`.
  - `test_second_job_refused` et `test_cancel_build` (le job passe à `cancelled`, aucun zip dans `packs/locaux`).
  - `test_clear_cache_refused_while_pack_job` : pendant un job (downloader qui bloque sur un `threading.Event`), `runner.clear_cache()` lève `ParcoursError`.
  - `test_proposal` : `proposal("epinal-2026-12")["toml"] == 'nom = "epinal"\ncentre = [48.1724, 6.4496]\nrayon_km = 10\n'` et l'URL commence par `https://github.com/romigour/CoachCloclo/new/master?filename=cartes%2Fpacks%2Fepinal.toml&value=` et contient `message=Pack+de+cartes+%3A+Epinal`.
- [ ] **Step 2 :** `uv run pytest tests/services/test_packs_service.py -q` → échec à l'import.
- [ ] **Step 3 : implémenter** `PacksService`. Construction : `build_pack(nom, lat, lon, cote_km / 2, travail=<root du cache>, sortie=<root>/packs/locaux, downloader=downloader_factory(), today=today(), progress=…)` sous `runner.hold()`, puis `packs.install_zip(...)`, puis ajout à `locaux.json`. Annulation : `JobCancelled` levé par le `progress` quand l'évènement d'annulation est posé (même idée que `avant_telechargement` dans `zone.py`). Un seul job conservé (le dernier).
- [ ] **Step 4 : tests d'API en échec** dans `tests/api/test_parcours_api.py` avec un `FakePacksService` (comme `FakeRunner`) : codes et formes de chaque route ci-dessus, `POST /parcours/packs/build` avec `cote_km: 25` → 422, `DELETE` sur id inconnu (le faux lève `ParcoursError`) → 422 code `invalid` (traduction existante de `CoachError`).
- [ ] **Step 5 : implémenter les routes** dans `app.py` ; `uv run pytest tests/api tests/services tests/parcours -q` → tout passe.
- [ ] **Step 6 :** commit `feat(packs): service et API de gestion des packs`.

### Task 3 : fichiers de pack du dépôt et validation

**Files :**
- Create : `coach/parcours/pack_spec.py`, `cartes/packs/nancy.toml`, `cartes/README.md`
- Modify : `coach/cli.py` (`parcours-pack --spec`, nouvelle commande `parcours-pack-check`)
- Test : `tests/parcours/test_pack_spec.py`, `tests/test_cli.py`

**Interfaces :**
- Consumes : `spec_toml` (Task 2) pour l'aller-retour.
- Produces : `@dataclass(frozen=True) PackSpec(nom: str, lat: float, lon: float, rayon_km: float)` ; `load_spec(path: Path) -> PackSpec` (lève `ValueError` en français) ; `check_spec(spec: PackSpec, fichier: Path, catalogue: list[PackInfo]) -> list[str]` (problèmes, vide si OK).

- [ ] **Step 1 : tests en échec** :
  - `test_load_spec_roundtrip` : `load_spec` d'un fichier écrit par `spec_toml("epinal", 48.1724, 6.4496, 15)` → `PackSpec("epinal", 48.1724, 6.4496, 15)`.
  - `test_load_spec_rejects` (paramétré) : clé manquante, clé en trop, `centre` de longueur 1, `rayon_km = 0`, `rayon_km = 80`, nom `"Épinal"` → `ValueError`.
  - `test_check_spec_name_must_match_file` : `nom = "metz"` dans `epinal.toml` → un problème.
  - `test_check_spec_overlap_other_pack` : catalogue avec Nancy, spec `toul` centrée à 10 km de Nancy → un problème qui cite « Nancy » ; même spec nommée `nancy` → aucun (mise à jour).
  - `cartes/packs/nancy.toml` passe `check_spec` avec le centre et le rayon de la commande qui a produit `nancy-2026-12` (48.6921, 6.1844, 15).
  - CLI : `parcours-pack-check cartes/packs/nancy.toml` (catalogue simulé par `monkeypatch` de `packs.fetch_catalogue`) → code 0 ; fichier invalide → code 1 et le problème sur la sortie.
- [ ] **Step 2 :** `uv run pytest tests/parcours/test_pack_spec.py tests/test_cli.py -q` → échec.
- [ ] **Step 3 : implémenter** (`tomllib`), ajouter `--spec` à `parcours-pack` (exclusif avec `nom`/`--centre`/`--rayon-km`), écrire `cartes/README.md` (format du fichier, ce que fait la CI, comment proposer sans l'app).
- [ ] **Step 4 :** tests → passent.
- [ ] **Step 5 :** commit `feat(cartes): fichiers déclaratifs des packs et validation`.

### Task 4 : workflow de la release `cartes`

**Files :**
- Create : `.github/workflows/cartes.yml`

- [ ] **Step 1 : écrire le workflow.** Job `check` sur `pull_request` (`paths: cartes/packs/**`) : `uv run coach parcours-pack-check` sur les `.toml` ajoutés ou modifiés (`git diff --name-only --diff-filter=AM origin/${{ github.base_ref }}...HEAD -- cartes/packs`). Job `publish` sur `push` vers `master` (mêmes `paths`) + `workflow_dispatch` (entrée `fichier`) : `permissions: contents: write`, `timeout-minutes: 120`, pour chaque fichier ajouté ou modifié par le push (`github.event.before..github.sha`) : `uv run coach parcours-pack --spec "$f" --sortie dist/cartes`, puis `gh release upload cartes dist/cartes/*.zip dist/cartes/catalogue.json --clobber` (`GH_TOKEN: ${{ github.token }}`). `concurrency: cartes` (pas deux publications en parallèle : le catalogue serait écrasé).
- [ ] **Step 2 : vérifier la syntaxe** : `uvx check-jsonschema --builtin-schema vendor.github-workflows .github/workflows/cartes.yml` → `ok`.
- [ ] **Step 3 :** commit `ci(cartes): construit et publie les packs proposés`. Le premier vrai passage se vérifie après fusion, par le mainteneur (ne pas lancer ni surveiller la CI depuis la session).

### Task 5 : client API et utilitaires front

**Files :**
- Modify : `web/src/lib/api.ts`
- Create : `web/src/lib/packs.ts`, `web/src/lib/packs.test.ts`

**Interfaces :**
- Produces (api.ts) : types `PackView`, `PackJob`, `PacksPage` (miroirs de Task 2) ; `api.packs(refresh = false)`, `api.packInstall(id)`, `api.packRemove(id, refuser)`, `api.packBuild({nom, lat, lon, cote_km})`, `api.packJob()`, `api.packCancel()`, `api.packProposal(id)`.
- Produces (packs.ts) : `slugNom(lieu: string): string` (minuscules, sans accents, espaces/ponctuation → `-`, 40 car. max), `fmtTaille(octets: number): string` (`"23,8 Mo"`), `fmtCentre([lat, lon]): string` (`"48,69° N · 6,18° E"`, S/O pour les négatifs), `tailleEstimee(coteKm: number): string` (`"≈ 24 Mo"` pour 30), `byTab(packs: PackView[]): { installes, disponibles, mesPacks }` (installes = installed|update ; disponibles = available ; mesPacks = local|published), `STATUS_LABEL: Record<PackView["status"], string>` = À jour / Mise à jour / Disponible / Local · non publié / Publié.

- [ ] **Step 1 : tests en échec** (`packs.test.ts`) : `slugNom("Saint-Dié-des-Vosges") === "saint-die-des-vosges"`, `slugNom("Épinal (88)") === "epinal-88"`, `fmtTaille(23765536) === "23,8 Mo"`, `fmtCentre([48.6921, 6.1844]) === "48,69° N · 6,18° E"`, `fmtCentre([-33.9, -70.6]) === "33,90° S · 70,60° O"`, `tailleEstimee(30) === "≈ 24 Mo"`, `byTab` répartit un exemple de chaque statut ; test `shows installed packs when catalogue is empty` côté `byTab` (aucun `available` → `disponibles` vide, `installes` garde les installés).
- [ ] **Step 2 :** `cd web; npx vitest run src/lib/packs.test.ts` → échec.
- [ ] **Step 3 : implémenter.**
- [ ] **Step 4 :** test → passe.
- [ ] **Step 5 :** commit `feat(packs): client API et utilitaires des packs`.

### Task 6 : page « Packs de cartes »

**Files :**
- Create : `web/src/routes/Packs.svelte`, `web/src/routes/Packs.test.ts`, `web/src/components/parcours/PacksMap.svelte`, `web/src/components/parcours/BuildPackForm.svelte`, `web/src/components/parcours/RemovePackDialog.svelte`, `web/src/test/PacksMapStub.svelte`
- Modify : `web/src/App.svelte` (route `packs` ← `#/parcours/packs`, import dynamique comme Parcours), `web/src/components/Sidebar.svelte` (lien Parcours actif aussi sur `packs`), `web/src/routes/Parcours.svelte` (entrée `<a href="#/parcours/packs">Packs de cartes…</a>` dans `#parcours-options`, avant « Vider le cache des zones »), `web/src/routes/Parcours.test.ts`

**Interfaces :**
- Consumes : Task 5.
- `PacksMap` props : `packs: PackView[]`, `selected: string | null`, `pick?: { centre: LatLon; coteKm: number } | null` (carré orange en pointillé), `onpick?: (p: LatLon) => void`, `onselect?: (id: string) => void`. Rectangles : vert plein pour installed/update/local/published, orange pointillé pour available.
- `BuildPackForm` props : `onbuilt: () => void`. Champs : lieu (géocodage `api.parcoursGeocode`, le choix remplit centre et nom via `slugNom`), nom, côté (4 boutons à `aria-pressed`), estimation, bouton « Construire le pack ».
- `RemovePackDialog` props : `pack: PackView`, `onclose`, `onremoved`. Texte et case « Ne plus l'installer automatiquement quand je génère dans cette zone » comme la maquette.

- [ ] **Step 1 : tests en échec** (`Packs.test.ts`, `fetch` stubé comme `Parcours.test.ts`, `PacksMap` stubé) :
  - les trois onglets affichent leurs compteurs ; l'onglet Installés liste Nancy « À jour » et Metz « Mise à jour » ;
  - cliquer « Supprimer du poste » ouvre la boîte, cocher la case puis confirmer appelle `DELETE /api/parcours/packs/metz-2026-06?refuser=1` puis recharge la liste ;
  - onglet Disponibles : « Installer » appelle `POST .../install`, la ligne montre `job.detail` tant que `GET /api/parcours/packs/job` est `running`, « Annuler » appelle `DELETE /api/parcours/packs/job` ;
  - « Actualiser le catalogue » appelle `GET /api/parcours/packs?refresh=1` ;
  - formulaire de création : choisir un lieu du géocodage remplit le nom (`epinal`), côté 20 km → « ≈ 11 Mo », « Construire le pack » envoie `{nom:"epinal", lat, lon, cote_km:20}` ;
  - onglet Mes packs : « Proposer sur GitHub » appelle `GET .../proposal` puis `window.open(url, "_blank", "noopener")` ; un pack `published` montre « Publié » et pas de bouton Proposer ;
  - erreur 422 sur la suppression → message de l'API en `role="alert"`.
  - `Parcours.test.ts` : le menu Options contient le lien « Packs de cartes… » vers `#/parcours/packs`.
- [ ] **Step 2 :** `cd web; npx vitest run src/routes/Packs.test.ts src/routes/Parcours.test.ts` → échec.
- [ ] **Step 3 : implémenter** en suivant la maquette (en-tête avec retour « Parcours », onglets, liste + carte et détail, boîte de suppression, formulaire, encadré des 5 étapes de proposition). Réutiliser les classes de `app.css` (`card`, `modal`, `primary`, `ghost`, `meta`) ; styles propres dans le `<style>` du composant.
- [ ] **Step 4 :** `cd web; npm test` → tout passe ; `npm run build` → sans erreur.
- [ ] **Step 5 :** commit `feat(packs): page de gestion des packs de cartes`.

### Task 7 : vérification d'ensemble

- [ ] `uv run pytest -q` et `cd web; npm test` → tout passe.
- [ ] Lancer l'app (skill `run`), ouvrir `#/parcours/packs` : Nancy apparaît (installé ou disponible) ; installer puis supprimer Nancy ; construire un petit pack (côté 20 km) et ouvrir le lien de proposition sans valider la PR.
- [ ] Commit éventuel des retouches, puis PR vers `master`.
