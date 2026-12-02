# Envoi d'un parcours sur la montre — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** un bouton « Envoyer sur la montre » sur l'écran Parcours crée la proposition choisie dans les Parcours de Garmin Connect, sous un nom pré-rempli et modifiable.

**Architecture :** une fonction pure transforme le GPX du job (le même que le téléchargement) en objet « course » Garmin. Le port Garmin gagne `create_course`. Une route `POST /api/parcours/jobs/{job}/proposals/{pid}/garmin` relie les deux. Côté écran, un bouton ouvre un panneau avec le nom.

**Tech Stack :** Python 3 / FastAPI / pydantic / gpxpy / `garminconnect` 0.3.x ; Svelte 5 + vitest.

**Spec :** `docs/superpowers/specs/2026-12-02-export-parcours-montre-design.md`

## Contraintes globales

- Champs du parcours (validés le 2026-12-02 par un envoi réel) : `activityTypePk` = 1, `rulePK` = 2, `sourceTypeId` = 3, `coordinateSystem` = `originalCoordinateSystem` = `targetCoordinateSystem` = `"WGS84"`.
- Nom : nettoyé par `strip`, longueur de 1 à 60 caractères (`NAME_MAX = 60`).
- Nom par défaut : `route_name(kind, distance_km, d_plus_m)` (« Boucle 12,3 km · D+ 240 m »).
- Textes de l'écran : bouton « Envoyer sur la montre », champ « Nom du parcours », boutons « Envoyer » / « Annuler », succès « Parcours envoyé : synchronise ta montre pour le retrouver dans Navigation ».
- 404 « Parcours introuvable » si le job ou la proposition n'existe plus (même message que le GPX).
- Pas d'écran Parcours en lecture seule (mobile) : rien à faire de ce côté, ne pas l'ajouter à `ROUTES` en `READONLY`.
- Tests : `uv run pytest` (racine) et `npm --prefix web test`.

## Points d'attention pour la relecture

1. Nom fait d'espaces : refus par l'API (422) et bouton « Envoyer » désactivé à l'écran (tâches 3 et 4).
2. Job remplacé par une nouvelle génération pendant que le panneau est ouvert : 404 et message « Parcours introuvable » dans le panneau (tâches 3 et 4).
3. Connexion Garmin expirée : le 401 existant (« Connexion Garmin requise ») s'affiche dans le panneau, qui reste ouvert pour réessayer (tâche 4).
4. Double clic sur « Envoyer » : une seule requête, bouton désactivé pendant l'envoi (tâche 4).
5. Changement de proposition avec le panneau ouvert : le panneau se ferme, et à la réouverture le nom par défaut est celui de la nouvelle proposition (tâche 4).

---

### Tâche 1 : GPX → parcours Garmin

**Fichiers :**
- Créer : `coach/export/garmin_course.py`
- Test : `tests/export/test_garmin_course.py`

**Interfaces :**
- Consomme : `coach.parcours.geo.haversine_m((lat, lon), (lat, lon)) -> float`, `coach.analysis.gpx.analyze_gpx(bytes) -> GpxSummary` (lève `GpxError`).
- Produit : `gpx_to_course(gpx_text: str, name: str) -> dict`.

- [ ] **Étape 1 : écrire les tests qui échouent**

Construire dans le test un GPX de 3 points avec altitude (via `coach.parcours.trace.to_gpx([(48.0, 6.0, 200.0), (48.001, 6.0, 210.0), (48.002, 6.001, 205.0)], "x")`).

```python
def test_course_fields():
    c = gpx_to_course(GPX, "Ma boucle")
    assert c["courseName"] == "Ma boucle"
    assert (c["activityTypePk"], c["rulePK"], c["sourceTypeId"]) == (1, 2, 3)
    assert c["coordinateSystem"] == c["originalCoordinateSystem"] == c["targetCoordinateSystem"] == "WGS84"
    assert c["courseId"] is None and c["coursePoints"] == []

def test_geo_points_cumulative_distance_and_elevation():
    pts = gpx_to_course(GPX, "x")["geoPoints"]
    assert [p["elevation"] for p in pts] == [200.0, 210.0, 205.0]
    assert pts[0]["distance"] == 0.0
    assert pts[1]["distance"] == pytest.approx(111.2, abs=0.5)
    assert all(p["timestamp"] is None for p in pts)

def test_totals_box_start_and_line():
    c = gpx_to_course(GPX, "x")
    pts = c["geoPoints"]
    assert c["distanceMeter"] == pytest.approx(pts[-1]["distance"], abs=0.01)
    s = analyze_gpx(GPX.encode())
    assert (round(c["elevationGainMeter"]), round(c["elevationLossMeter"])) == (s.d_plus_m, s.d_minus_m)
    assert c["startPoint"] == pts[0]
    assert c["boundingBox"]["lowerLeft"] == {"latitude": 48.0, "longitude": 6.0}
    assert c["boundingBox"]["upperRight"] == {"latitude": 48.002, "longitude": 6.001}
    assert c["courseLines"] == [{"courseId": None, "sortOrder": 1, "numberOfPoints": 3,
        "distanceInMeters": c["distanceMeter"], "bearing": 0.0, "points": None,
        "coordinateSystem": None, "originalCoordinateSystem": None}]

def test_invalid_gpx_raises():
    with pytest.raises(GpxError):
        gpx_to_course("<gpx/>", "x")
```

- [ ] **Étape 2 : lancer les tests, ils échouent** — `uv run pytest tests/export/test_garmin_course.py -v` → échec à l'import.

- [ ] **Étape 3 : implémenter `gpx_to_course` dans `coach/export/garmin_course.py`**

Lire les points avec `gpxpy` (toutes pistes et segments). La distance cumulée se calcule avec `haversine_m`, arrondie au centimètre. Le D+ et le D− sont ceux d'`analyze_gpx`, pour avoir les chiffres de l'écran ; une valeur `None` donne 0. `boundingBox` contient `center: None` et les quatre drapeaux `lowerLeftLatIsSet`, `lowerLeftLongIsSet`, `upperRightLatIsSet` et `upperRightLongIsSet` à `True`. Les booléens `favorite`, `hasPaceBand`, `hasPowerGuide`, `hasTurnDetectionDisabled`, `includeLaps`, `openStreetMap` et `matchedToSegments` sont à `False`. Tous les autres champs du modèle reçu de Garmin (voir la spec) sont à `None`. Une docstring en tête du module renvoie vers la spec.

- [ ] **Étape 4 : lancer les tests, ils passent** — même commande → PASS.

- [ ] **Étape 5 : commit** — `feat(parcours): conversion GPX vers parcours Garmin`

### Tâche 2 : `create_course` sur le port Garmin

**Fichiers :**
- Modifier : `coach/garmin/port.py` (Protocol + `FakeGarminClient`), `coach/garmin/client.py` (section « écriture »)
- Tests : `tests/garmin/test_client.py`, test du fake à côté des tests existants du fake (ou dans `tests/garmin/test_client.py` s'il n'y en a pas)

**Interfaces :**
- Produit : `GarminPort.create_course(self, course: dict) -> int` (courseId) ; `FakeGarminClient.courses: dict[int, dict]`, identifiants à partir de 8000.

- [ ] **Étape 1 : écrire les tests qui échouent**

```python
def test_create_course_returns_course_id():
    lib = FakeLib({"create_course": {"courseId": 533096206}})
    assert GarminClient(lib).create_course({"courseName": "x"}) == 533096206
    assert lib.seen[-1][0] == "create_course" and lib.seen[-1][1] == ({"courseName": "x"},)

def test_create_course_without_id_is_unavailable():
    with pytest.raises(GarminUnavailable):
        GarminClient(FakeLib({"create_course": {}})).create_course({})

def test_fake_create_course():
    g = FakeGarminClient()
    cid = g.create_course({"courseName": "x"})
    assert g.courses[cid] == {"courseName": "x"} and g.calls == ["create_course"]
    g.fail_on.add("create_course")
    with pytest.raises(GarminUnavailable):
        g.create_course({})
```

Si `FakeLib` n'expose pas encore `create_course`, l'ajouter comme les autres méthodes d'écriture (même `_answer`).

- [ ] **Étape 2 : lancer les tests, ils échouent** — `uv run pytest tests/garmin -v -k course` → FAIL.

- [ ] **Étape 3 : implémenter.** Le client réel fait `self._id(self._call(self._api.create_course, course), "courseId")`. Le fake fait `self._check("create_course", write=True)`, puis stocke le parcours et renvoie l'identifiant. Ajouter la méthode au `Protocol`.

- [ ] **Étape 4 : lancer les tests, ils passent** — `uv run pytest tests/garmin -v` → PASS.

- [ ] **Étape 5 : commit** — `feat(garmin): création de parcours (course)`

### Tâche 3 : nom par défaut et route d'envoi

**Fichiers :**
- Modifier : `coach/parcours/models.py` (`RouteProposal.name: str`), `coach/parcours/trace.py:286-306` (`to_proposal` remplit `name`), `coach/services/parcours.py` (fonction d'envoi), `coach/api/app.py` (route après `parcours_gpx`)
- Tests : `tests/parcours/test_trace.py` (ou le test existant de `to_proposal`), `tests/api/test_parcours_api.py`

**Interfaces :**
- Consomme : `gpx_to_course` (tâche 1), `GarminPort.create_course` (tâche 2), `ParcoursRunner.gpx_file(job_id, pid) -> tuple[str, str] | None`.
- Produit : `RouteProposal.name: str` ; `send_course(runner, garmin: GarminPort, job_id: str, proposal_id: str, name: str) -> int | None` dans `coach/services/parcours.py` (None si le GPX est introuvable) ; route `POST /api/parcours/jobs/{job_id}/proposals/{proposal_id}/garmin`, corps `{"name": str}`, réponse `{"course_id": int}`.

- [ ] **Étape 1 : écrire les tests qui échouent**

```python
# test de to_proposal : le nom suit route_name
assert proposal.name == route_name(kind, check.distance_km, check.d_plus_m)

# tests/api/test_parcours_api.py — FakeRunner.gpx_file renvoie un vrai GPX de 3 points pour (j1, p1)
def test_send_course_to_garmin(make_client, runner, fake_garmin):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": "  Ma boucle  "})
    assert r.status_code == 200
    cid = r.json()["course_id"]
    assert fake_garmin.courses[cid]["courseName"] == "Ma boucle"

def test_send_course_unknown_404(make_client, runner, fake_garmin):
    r = make_client(parcours_runner=runner).post("/api/parcours/jobs/j1/proposals/p9/garmin", json={"name": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "Parcours introuvable"
    assert fake_garmin.courses == {}

@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_send_course_invalid_name_422(make_client, runner, fake_garmin, name):
    r = make_client(parcours_runner=runner).post("/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": name})
    assert r.status_code == 422 and fake_garmin.courses == {}

def test_send_course_garmin_auth_401(make_client, runner):
    r = make_client(parcours_runner=runner, garmin="auth").post(
        "/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": "x"})
    assert r.status_code == 401
```

Le GPX de `FakeRunner` change : adapter l'assertion `r.text == "<gpx/>"` de `test_download_gpx_headers`, en comparant à la même constante. Mettre à jour `test_get_job_state` et les fabriques de propositions qui construisent `RouteProposal` (`tests/parcours/factories.py`, etc.) pour ajouter `name`.

- [ ] **Étape 2 : lancer les tests, ils échouent** — `uv run pytest tests/api/test_parcours_api.py tests/parcours -v` → FAIL.

- [ ] **Étape 3 : implémenter.**
  - Le corps de la requête est `CourseBody`, avec `name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX)]` et `NAME_MAX = 60` défini dans `coach/export/garmin_course.py`.
  - La route reçoit `garmin: GarminDep` et appelle `send_course(parcours(), garmin, …)`. Un résultat `None` renvoie `_error(404, "not_found", "Parcours introuvable")`.
  - `send_course` lit `runner.gpx_file`, construit le parcours avec `gpx_to_course` puis appelle `garmin.create_course`.

- [ ] **Étape 4 : lancer les tests, ils passent** — `uv run pytest` → PASS (toute la suite, à cause du nouveau champ `name`).

- [ ] **Étape 5 : commit** — `feat(parcours): route d'envoi d'un parcours sur Garmin`

### Tâche 4 : bouton et panneau sur l'écran Parcours

**Fichiers :**
- Modifier : `web/src/lib/api.ts` (type `RouteProposal.name`, `parcoursSendToGarmin`), `web/src/routes/Parcours.svelte` (à côté du lien GPX, ligne ~385)
- Test : `web/src/routes/Parcours.test.ts` (ajouter `name` à `prop()` et gérer la nouvelle URL dans le `fetch` simulé)

**Interfaces :**
- Consomme : la route de la tâche 3.
- Produit : `api.parcoursSendToGarmin(jobId: string, pid: string, name: string) => Promise<{ course_id: number }>` (via `post`, URL encodée comme `parcoursGpxUrl`).

- [ ] **Étape 1 : écrire les tests qui échouent** (`prop()` reçoit `name: "Boucle 12,2 km · D+ 158 m"`)

```ts
test("envoi sur la montre avec le nom par défaut", async () => {
  render(Parcours); await generate();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer sur la montre" }));
  const field = screen.getByLabelText("Nom du parcours") as HTMLInputElement;
  expect(field.value).toBe("Boucle 12,2 km · D+ 158 m");
  await fireEvent.input(field, { target: { value: "Sortie du dimanche" } });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await vi.runAllTimersAsync();
  const sent = calls.filter((c) => c.url === "/api/parcours/jobs/j1/proposals/p1/garmin");
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ method: "POST", body: { name: "Sortie du dimanche" } });
  expect(screen.getByText("Parcours envoyé : synchronise ta montre pour le retrouver dans Navigation")).toBeInTheDocument();
});

test("nom vide : Envoyer désactivé", …);          // valeur "   " → bouton Envoyer disabled
test("double clic : une seule requête", …);         // deux clics avant la réponse → 1 appel
test("erreur Garmin affichée, panneau ouvert", …);  // réponse 401 {detail:"Connexion Garmin requise"} → texte visible, champ toujours là
test("job disparu : Parcours introuvable", …);       // réponse 404 → texte visible
test("changer de proposition ferme le panneau", …); // ouvrir, cliquer cards()[1], rouvrir → nom de p2
test("Annuler ferme le panneau sans requête", …);
```

- [ ] **Étape 2 : lancer les tests, ils échouent** — `npm --prefix web test -- Parcours` → FAIL.

- [ ] **Étape 3 : implémenter.**
  - Bouton secondaire « Envoyer sur la montre », avec une icône existante de `Icon.svelte`, placé à côté du lien GPX. Il ouvre un panneau sous l'en-tête du détail.
  - Le panneau contient le champ `<label>` « Nom du parcours » avec `maxlength="60"`, pré-rempli par `selected.name` à chaque ouverture, puis les boutons « Envoyer » et « Annuler ».
  - L'état local suit `idle | sending | sent | error`. « Envoyer » est désactivé si le nom nettoyé est vide ou pendant l'envoi.
  - En cas d'erreur, le message de l'API s'affiche dans le panneau (`role="alert"`). En cas de succès, le texte de succès s'affiche (`role="status"`).
  - Un changement de `selected` ou de `job` ferme le panneau.
  - Sur mobile, le bouton passe sous le lien GPX, en pleine largeur, comme `.gpx`.

- [ ] **Étape 4 : lancer les tests, ils passent** — `npm --prefix web test` → PASS ; `npm --prefix web run check` s'il existe.

- [ ] **Étape 5 : commit** — `feat(parcours): bouton d'envoi sur la montre`

### Tâche 5 : vérification réelle

- [ ] Lancer l'app de dev, générer une boucle et vérifier visuellement le bouton et le panneau.
- [ ] **Avec l'accord explicite de l'athlète**, envoyer une proposition sur son compte Garmin. Vérifier qu'elle apparaît dans Garmin Connect avec le nom choisi, une distance et un D+ identiques à l'écran, puis qu'elle s'affiche sur la montre. L'athlète supprime ensuite ce parcours de test ainsi que « TEST CoachCloclo – à supprimer » (courseId 533096206).
- [ ] Cocher la ligne de la ROADMAP si une entrée s'y prête, sinon ne rien changer.
