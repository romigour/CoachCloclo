# Bouton d'analyse des séances rattachées — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** le bandeau « Mettre à jour l'entraînement » s'affiche aussi quand des séances rattachées attendent leur analyse par Claude, avec un texte adapté.

**Architecture :** le cycle exposé par `GET /api/plan` et `GET /api/status` gagne un champ `pending_done` : le nombre d'ids de la file `pending_done` (état `sync`) qui sont des séances réalisées (`status == "done"`) du cycle actif. Ce nombre est calculé dans les lectures groupées déjà faites, sans aller-retour réseau supplémentaire. `AdjustBanner` s'affiche si `adjust_due || pending_done > 0`. Le bouton appelle toujours `POST /cycle/adjust`, qui transmet déjà la file à Claude.

**Tech Stack :** FastAPI + SQLModel (pytest), Svelte 5 (vitest + Testing Library).

**Spec :** `docs/superpowers/specs/2026-11-29-analyse-seances-rattachees-design.md`

## Global Constraints

- Textes exacts du bandeau :
  - séances seules : titre `1 séance réalisée à analyser` / `N séances réalisées à analyser`, sous-titre `Lance l'analyse quand tu as fini tes rattachements.`, bouton `Analyser avec Claude` ;
  - objectifs seuls : inchangés (`Tes objectifs ont changé`, `Lance la mise à jour quand tu as fini tes modifications.`, `Mettre à jour l'entraînement`) ;
  - les deux : titre `Tes objectifs ont changé et 1 séance est à analyser` / `… et N séances sont à analyser`, sous-titre et bouton des objectifs.
- `GET /api/plan` et `GET /api/status` restent à 3 envois au plus sur base distante (`test_plan_at_most_3_sends`, `test_status_at_most_3_sends`).
- Lecture Turso (PWA mobile) : `pending_done: 0`.
- Aucun changement de `POST /activities/{id}/match`, `POST /cycle/adjust` ni de la synchro.
- Choix d'implémentation : le filtre « réalisée » se fait sur `Session.status == "done"`, sans vérifier l'activité. `post_match` ne passe une séance en `done` qu'au rattachement, et la remet en `exported`/`todo` quand sa dernière activité part. Le résultat est donc le même que `done_pairs`, sans lire les activités.

## Review Focus

- File contenant une séance d'un cycle précédent (cycle clos avant la synchro) : elle ne doit pas être comptée (test en Tâche 1).
- Séance détachée : le compteur retombe à 0 et le bandeau disparaît (test API en Tâche 1).
- État `sync` absent ou JSON invalide : `pending_done` vaut 0, sans erreur 500 (test en Tâche 1).
- Après le clic, la proposition vide la file : au rechargement suivant, le compteur vaut 0 (déjà couvert par `mark_proposed`, vérifié en Tâche 1).
- `GET /status` et `GET /plan` donnent le même JSON sur base distante et en local (`test_cloud_and_local_json_identical`, à relancer en Tâche 1).

---

### Task 1: Compteur `pending_done` côté API

**Files:**
- Modify: `coach/services/sync.py` (ajout de `pending_done_count`, `load_sync_state` réutilise le parseur)
- Modify: `coach/plan/repo.py` (ajout de `done_session_ids_stmt`)
- Modify: `coach/api/app.py` (`_cycle_dict`, `get_status`, `get_plan`)
- Test: `tests/services/test_sync.py`, `tests/api/test_app.py`

**Interfaces:**
- Produces :
  - `parse_sync_state(raw: dict | None) -> SyncState` dans `coach/services/sync.py` : `None` ou invalide donne `SyncState()`. `load_sync_state` devient `parse_sync_state(repo.get_state(SYNC_KEY))`.
  - `pending_done_count(done_ids: Iterable[int], raw: dict | None) -> int` : nombre d'ids de `parse_sync_state(raw).pending_done` présents dans `done_ids`.
  - `done_session_ids_stmt() -> Select` dans `coach/plan/repo.py` : `select(Session.id)` des séances `status == "done"` du cycle actif (sous-requête sur `active_cycle_stmt`, ou jointure `Cycle.status == "active"`).
  - `_cycle_dict(cycle: Cycle, pending_done: int = 0) -> dict` : ajoute la clé `"pending_done"`. Les autres appelants (`patch_cycle`, `post_next_cycle`, `last_cycle`, `post_generate`…) gardent la valeur par défaut 0.
  - JSON : `cycle.pending_done: int` dans `/api/plan` et `/api/status`.

- [ ] **Step 1: Write the failing tests**

`tests/services/test_sync.py` :

```python
def test_pending_done_count_keeps_only_done_ids():
    assert pending_done_count([3, 5], {"pending_done": [3, 4, 5]}) == 2

def test_pending_done_count_without_state():
    assert pending_done_count([3], None) == 0
    assert pending_done_count([3], {"pending_done": "oops"}) == 0
```

`tests/api/test_app.py` (réutilise `_plan_and_activity`) :

```python
def test_plan_and_status_count_pending_done(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 0
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 1
    assert client.get("/api/status").json()["cycle"]["pending_done"] == 1
    client.post(f"/api/activities/{act.id}/match", json={"session_id": None})
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 0
    assert client.get("/api/status").json()["cycle"]["pending_done"] == 0

def test_pending_done_ignores_ids_outside_active_cycle(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    add_pending_done(repo, 999_999)  # séance inexistante ou d'un ancien cycle
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 1

def test_adjust_clears_pending_done_count(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    client.post("/api/cycle/accept")  # adapter à la façon dont les tests existants valident le plan, si `_plan_and_activity` ne le fait pas
    assert client.post("/api/cycle/adjust").status_code == 200
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 0
```

Pour le troisième test, regarder comment les tests existants de `/cycle/adjust` valident le plan et branchent le faux LLM, et faire pareil.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/services/test_sync.py tests/api/test_app.py -k "pending_done" -q`
Expected: FAIL (`pending_done_count` introuvable, `KeyError: 'pending_done'`).

- [ ] **Step 3: Implement**

- `sync.py` : `parse_sync_state` et `pending_done_count` comme dans Interfaces.
- `repo.py` : `done_session_ids_stmt`.
- `get_status` : ajouter `done_session_ids_stmt()` et `state_stmt(SYNC_KEY)` au `read_batch` existant. Passer `pending_done_count(ids, json.loads(row.value_json) if row else None)` à `_cycle_dict(cycle, …)`. Seulement pour `cycle`, pas pour `last_cycle`.
- `get_plan` : ajouter `state_stmt(SYNC_KEY)` au deuxième `read_batch`. Prendre comme `done_ids` les `s.id` des `sessions` lues dont `s.status == "done"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q`
Expected: tout passe, y compris `test_plan_at_most_3_sends`, `test_status_at_most_3_sends` et `test_cloud_and_local_json_identical`.

- [ ] **Step 5: Commit**

```bash
git add coach/services/sync.py coach/plan/repo.py coach/api/app.py tests/services/test_sync.py tests/api/test_app.py
git commit -m "feat(api): nombre de séances rattachées en attente d'analyse sur le cycle"
```

### Task 2: Bandeau adapté côté web

**Files:**
- Modify: `web/src/lib/api.ts` (type `Cycle`)
- Modify: `web/src/lib/turso/mappers.ts` (`cycleDict`)
- Modify: `web/src/components/AdjustBanner.svelte`
- Test: `web/src/components/AdjustBanner.test.ts`, `web/src/components/AdjustBanner.readonly.test.ts`

**Interfaces:**
- Consumes : `cycle.pending_done: int` de la Tâche 1.
- Produces : `Cycle.pending_done: number` (obligatoire). `cycleDict` renvoie `pending_done: 0`, avec un commentaire comme pour `adjust_due`.

- [ ] **Step 1: Write the failing tests**

Dans `AdjustBanner.test.ts`, ajouter `pending_done: 0` à `pendingCycle`, puis :

```ts
const doneOnly = { ...pendingCycle, adjust_due: false, pending_done: 2 };

test("shown when attached sessions wait for analysis", () => {
  render(AdjustBanner, { cycle: doneOnly });
  expect(screen.getByText("2 séances réalisées à analyser")).toBeVisible();
  expect(screen.getByText("Lance l'analyse quand tu as fini tes rattachements.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Analyser avec Claude" })).toBeEnabled();
});

test("singular for one session", () => {
  render(AdjustBanner, { cycle: { ...doneOnly, pending_done: 1 } });
  expect(screen.getByText("1 séance réalisée à analyser")).toBeVisible();
});

test("goals and sessions together: one banner, one button", () => {
  render(AdjustBanner, { cycle: { ...pendingCycle, pending_done: 1 } });
  expect(screen.getByText("Tes objectifs ont changé et 1 séance est à analyser")).toBeVisible();
  expect(screen.getAllByRole("button")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Mettre à jour l'entraînement" })).toBeEnabled();
});

test("the analyse button requests one adjustment", async () => {
  const { f, release } = mock();
  const onproposal = vi.fn();
  render(AdjustBanner, { cycle: doneOnly, onproposal });
  await fireEvent.click(screen.getByRole("button", { name: "Analyser avec Claude" }));
  release();
  await waitFor(() => expect(onproposal).toHaveBeenCalledWith(12));
  expect(f.mock.calls.map((c) => [c[0], c[1]?.method])).toEqual([["/api/cycle/adjust", "POST"]]);
});
```

Étendre le `test.each` « hidden when » : ajouter `pending_done: 2` dans les cas « draft plan » et « plan to regenerate », pour vérifier que ces conditions masquent aussi le bandeau des séances. Garder le cas « nothing pending » avec `pending_done: 0`.

Dans `AdjustBanner.readonly.test.ts` : ajouter `pending_done: 0` à la fixture du cycle.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/components/AdjustBanner`
Expected: FAIL sur les nouveaux tests (texte introuvable).

- [ ] **Step 3: Implement**

- `api.ts` : `pending_done: number;` dans `Cycle`, avec un commentaire (« séances rattachées en attente d'analyse par Claude »).
- `mappers.ts` : `pending_done: 0`.
- `AdjustBanner.svelte` : `shown` devient `!!cycle && (cycle.adjust_due || cycle.pending_done > 0) && cycle.plan_accepted && !cycle.needs_generation`. Le titre, le sous-titre et le bouton sont dérivés selon les textes exacts des Global Constraints. Le `aria-label` de la section reste `Plan à mettre à jour`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd web && npx vitest run`
Expected: tout passe. Les fixtures `Cycle` des autres tests n'ont pas `pending_done`, mais `undefined > 0` est faux, donc leur comportement ne change pas. On ne les modifie pas.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/lib/turso/mappers.ts web/src/components/AdjustBanner.svelte web/src/components/AdjustBanner.test.ts web/src/components/AdjustBanner.readonly.test.ts
git commit -m "feat(web): bandeau d'analyse des séances rattachées"
```
