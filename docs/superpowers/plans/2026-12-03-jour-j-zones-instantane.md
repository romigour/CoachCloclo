# Jour J : zones FC du dernier instantané — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** La base Jour J prend ses zones FC dans le dernier instantané athlète, pour qu'une FC repos Garmin vide ne bloque plus l'ouverture d'un objectif, son actualisation ni les conseils. Quand le chargement d'un objectif échoue, la page n'affiche plus la vue de l'objectif précédent.

**Architecture:** `_capture_basis` lit `hr` dans le `zones_json` de `repo.latest_snapshot()`. Il ne repasse par `zones_from_metrics` que s'il n'y a pas d'instantané, ou si celui-ci est illisible. Côté Svelte, `run()` vide la vue quand l'erreur porte sur un autre objectif que celui affiché.

**Tech Stack:** Python 3 / pydantic / SQLModel (pytest), Svelte 5 + Vitest + Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-03-jour-j-zones-instantane-design.md`

## Global Constraints

- On ne touche pas au choix de la FC repos (`coach/services/rest_hr.py`, `coach/analysis/rest_hr.py`) ni aux instantanés.
- Prédictions (`pred_*_s`) et `threshold_pace_s_km` de la base : toujours lus sur `garmin.metrics()`.
- Les bases Jour J déjà enregistrées ne sont pas recalculées (aucune migration).
- Sans instantané, le message reste « FC repos inconnue : synchronise ta montre avec Garmin Connect ».
- Textes et commentaires en français, avec les accents.

## Review Focus

1. Instantané dont le `zones_json` est illisible : on doit retomber sur le calcul Garmin, sans erreur 500. Test dans la tâche 1.
2. « Actualiser » (`refresh_basis`) avec une FC repos Garmin vide : il doit réussir grâce à l'instantané. Test dans la tâche 1.
3. Lecture d'un objectif dont la stratégie existe déjà : `garmin.metrics()` toujours lu une seule fois. Couvert par `test_first_read_creates_with_waypoints`, à garder vert.
4. Échec de « Actualiser » sur l'objectif affiché : la vue reste en place. Test dans la tâche 2.
5. Changement d'objectif qui échoue puis retour à un objectif valide : la vue réapparaît. Test dans la tâche 2.

---

### Task 1: Base Jour J depuis l'instantané

**Files:**
- Modify: `coach/services/race_strategy.py` (`_capture_basis` l. 53-63, appels l. 195 et 221)
- Test: `tests/services/test_race_strategy.py`

**Interfaces:**
- Consumes: `Repo.latest_snapshot() -> AthleteSnapshot | None`, `Zones.model_validate_json(str)`, `zones_from_metrics(Metrics) -> Zones`.
- Produces: `_capture_basis(repo: Repo, garmin: GarminPort) -> RaceBasis` (privée ; appelée par `_get_or_create` et `refresh_basis`).

- [ ] **Step 1: Write the failing tests**

Un helper de test ajoute un instantané :

```python
from coach.analysis.race_plan import RaceBasis
from coach.analysis.zones import Zones, hr_zones
from coach.plan.models import AthleteSnapshot

def add_snapshot(repo, garmin, hr_rest=50, zones_json=None):
    zones = Zones(pace=None, hr=hr_zones(190, hr_rest), source=["karvonen"])
    return repo.add(AthleteSnapshot(date=garmin.today(), hr_max=190, hr_rest=hr_rest,
                                    zones_json=zones_json or zones.model_dump_json()))

def basis(repo, goal):
    return RaceBasis.model_validate_json(repo.race_strategy(goal.id).basis_json)
```

Tests :

```python
def test_basis_takes_hr_zones_from_snapshot_when_garmin_rest_missing(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    add_snapshot(repo, garmin, hr_rest=50)
    garmin._metrics = Metrics(hr_max=190, hr_rest=None, pred_10k_s=2880)
    get_race_view(repo, garmin, goal.id)
    assert basis(repo, goal).hr == hr_zones(190, 50)

def test_snapshot_zones_win_over_garmin_rest(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    add_snapshot(repo, garmin, hr_rest=45)          # ex. saisie manuelle
    get_race_view(repo, garmin, goal.id)            # Garmin donne 50
    assert basis(repo, goal).hr == hr_zones(190, 45)

def test_refresh_basis_uses_snapshot_when_garmin_rest_missing(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    add_snapshot(repo, garmin, hr_rest=48)
    garmin._metrics = Metrics(hr_max=190, hr_rest=None, pred_10k_s=2400)
    refresh_basis(repo, garmin, goal.id)
    assert basis(repo, goal).hr == hr_zones(190, 48)
    assert basis(repo, goal).pred_10k_s == 2400

def test_basis_without_snapshot_and_garmin_rest_keeps_error(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    garmin._metrics = Metrics(hr_max=190, hr_rest=None)
    with pytest.raises(CoachError, match="FC repos inconnue : synchronise ta montre avec Garmin Connect"):
        get_race_view(repo, garmin, goal.id)

def test_unreadable_snapshot_zones_fall_back_on_garmin(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    add_snapshot(repo, garmin, zones_json="pas du json")
    get_race_view(repo, garmin, goal.id)            # Garmin : hr_rest=50
    assert basis(repo, goal).hr == hr_zones(190, 50)
```

Si `make_goal` crée déjà un instantané (via `add_goal`), le constater au step 2 et adapter le test « sans instantané » : supprimer les instantanés avant la lecture.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/services/test_race_strategy.py -k "snapshot_when or snapshot_zones or without_snapshot or unreadable" -v`
Expected: les deux tests « garmin_rest_missing » et `test_snapshot_zones_win_over_garmin_rest` échouent. Les tests « keeps_error » et « unreadable » passent déjà (repli actuel).

- [ ] **Step 3: Implement `_capture_basis(repo: Repo, garmin: GarminPort) -> RaceBasis`**

Pour `hr` : `Zones.model_validate_json(last.zones_json).hr` si `repo.latest_snapshot()` existe et que son JSON est lisible (`ValueError` attrapée). Sinon, `zones_from_metrics(m).hr`. Ajouter une docstring qui dit pourquoi : mêmes zones que les séances, avec la FC repos retenue. Mettre à jour les deux appels.

- [ ] **Step 4: Run the whole service test file**

Run: `pytest tests/services/test_race_strategy.py tests/services/test_race_advice.py -v`
Expected: PASS (y compris `test_first_read_creates_with_waypoints` : `metrics_reads == 1`).

- [ ] **Step 5: Commit**

```bash
git add coach/services/race_strategy.py tests/services/test_race_strategy.py
git commit -m "fix(jour-j): zones FC de la base prises dans le dernier instantané"
```

### Task 2: La page n'affiche plus la vue d'un autre objectif après un échec

**Files:**
- Modify: `web/src/routes/Race.svelte` (`run()`, l. 64-75)
- Test: `web/src/routes/Race.test.ts`

**Interfaces:**
- Consumes: `RaceView.goal_id`, prop `goal`.
- Produces: rien de nouveau.

- [ ] **Step 1: Write the failing tests**

```ts
test("a goal that fails to load does not show the previous goal's guide", async () => {
  const other: Goal = { ...goal, id: 9, race_date: "2027-05-22" };
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url.includes("/goals/9/")
      ? new Response(JSON.stringify({ code: "invalid", detail: "FC repos inconnue : synchronise ta montre avec Garmin Connect" }), { status: 422 })
      : new Response(JSON.stringify(view()), { status: 200 })));
  render(Race, { goals: [goal, other], goalId: 7 });
  await screen.findByRole("region", { name: "Conseils du coach" });
  await fireEvent.change(screen.getByLabelText("Objectif"), { target: { value: "9" } });
  expect(await screen.findByText(/FC repos inconnue/)).toBeVisible();
  expect(screen.queryByRole("region", { name: "Conseils du coach" })).toBeNull();
  // retour sur un objectif valide : la vue revient
  await fireEvent.change(screen.getByLabelText("Objectif"), { target: { value: "7" } });
  expect(await screen.findByRole("region", { name: "Conseils du coach" })).toBeVisible();
});

test("a failed refresh keeps the current goal's view", async () => {
  // GET 200 view() ; POST /refresh → 422 ; après le clic sur « Actualiser »,
  // le message d'erreur est visible et la région « Conseils du coach » est toujours là.
});
```

Pour le second test, prendre une vue qui affiche « Actualiser » (`usesBasis` : pas de temps visé, comme `view()`) et le même montage `fetch` que ci-dessus, avec `init?.method === "POST"` → 422.

- [ ] **Step 2: Run tests to verify the first fails**

Run: `cd web; npx vitest run src/routes/Race.test.ts`
Expected: le premier nouveau test échoue (la région des conseils reste affichée). Le second passe déjà.

- [ ] **Step 3: Implement**

Dans le `catch` de `run()` : si `view && view.goal_id !== goal.id`, vider `view` et `draft`, sans toucher à `missing`. Ajouter un commentaire d'une ligne disant pourquoi : le bouton des conseils viserait l'objectif sélectionné.

- [ ] **Step 4: Run the web tests and the build**

Run: `cd web; npm test; npm run build`
Expected: tous les tests passent, build sans erreur.

- [ ] **Step 5: Commit**

```bash
git add web/src/routes/Race.svelte web/src/routes/Race.test.ts
git commit -m "fix(jour-j): plus de vue d'un autre objectif quand le chargement échoue"
```
