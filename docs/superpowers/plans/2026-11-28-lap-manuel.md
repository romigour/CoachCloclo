# Lap manuel — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif :** une case « Lap manuel » à l'envoi d'une séance fractionnée. Quand elle est cochée,
l'échauffement et les récups se terminent au bouton Lap de la montre, et ce choix survit à tous les
renvois.

**Architecture :** `session_to_workout_json` reçoit un booléen `lap_manual` qui change la condition de fin
des étapes `warmup`/`recovery`. Le booléen est enregistré sur `Session` (nouvelle colonne) par
`export_session`. `_upload_and_schedule` le relit, ce qui couvre tous les renvois. Le front envoie la
case avec `POST /sessions/{id}/export`.

**Stack :** Python / FastAPI / SQLModel (pytest), Svelte 5 + vitest.

**Spec :** `docs/superpowers/specs/2026-11-28-lap-manuel-design.md`

## Contraintes globales

- Condition de fin Garmin : `{"conditionTypeId": 1, "conditionTypeKey": "lap.button"}`, sans `endConditionValue`.
- Seules les étapes `warmup` et `recovery` changent. `active` et `cooldown` restent identiques.
- L'option n'agit que si la séance contient au moins un `RepeatSpec`. Sinon, le workout est identique à
  celui sans option.
- Le découpage et la numérotation des étapes (`stepOrder`) restent inchangés.
- Libellé de la case : « Lap manuel : échauffement et récups se terminent au bouton Lap ».
- Changement de schéma : `SCHEMA_VERSION` 5 → 6 (`coach/plan/repo.py`), et `KNOWN_SCHEMA` 5 → 6
  (`web/src/lib/turso/db.ts`, avec son test).
- Écart assumé par rapport à la spec : `lap_manual` n'est **pas** exposé dans `_session_dict`, dans le
  type front `Session` ni dans les lectures Turso. Le dialogue ne s'ouvre que sur des séances
  « à envoyer », dont la valeur est toujours `false` : l'exposer ne servirait à rien.

## Points d'attention en revue

1. Une proposition du coach transforme une séance Lap en séance sans répétition : le renvoi ne doit pas
   laisser un échauffement au bouton Lap (couvert par la règle « au moins un `RepeatSpec` », test en tâche 1).
2. Une proposition appliquée à une séance exportée en Lap : la nouvelle version envoyée doit rester en
   Lap, puisque `lap_manual` n'est pas dans la liste des champs recopiés (test en tâche 2).
3. Le recalcul des zones FC (`needs_resend`) doit comparer des workouts construits avec la même option.
   Sinon, une séance Lap serait jugée différente à chaque fois (tâche 2).
4. Une base existante (schéma 5) doit recevoir la colonne à `false` sans perdre de données (test en tâche 2).
5. Un envoi sans `lap_manual` dans le corps de la requête (ancien client) doit rester accepté, avec
   `false` par défaut (test en tâche 2).

---

### Tâche 1 : workout Garmin avec fin au bouton Lap

**Fichiers :**
- Modifier : `coach/export/garmin_workout.py` (`_step`, `session_to_workout_json`)
- Test : `tests/export/test_garmin_workout.py`

**Interfaces :**
- Produit : `session_to_workout_json(session: SessionSpec, zones: Zones, *, name: str, lap_manual: bool = False) -> dict`

- [ ] **Étape 1 : écrire les tests qui échouent** (avec `INTERVALS_SESSION` et `EF_HR_SESSION`, déjà définis)

```python
_LAP = {"conditionTypeId": 1, "conditionTypeKey": "lap.button"}

def test_lap_manual_ends_warmup_and_recovery_on_lap_button():
    w = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x", lap_manual=True)
    warmup, repeat, cooldown = w["workoutSegments"][0]["workoutSteps"]
    active, recovery = repeat["workoutSteps"]
    assert warmup["endCondition"] == _LAP and "endConditionValue" not in warmup
    assert recovery["endCondition"] == _LAP and "endConditionValue" not in recovery
    assert active["endCondition"]["conditionTypeKey"] == "distance" and active["endConditionValue"] == 400
    assert cooldown["endCondition"]["conditionTypeKey"] == "time" and cooldown["endConditionValue"] == 600
    assert warmup["description"] == "Prévu : 15 min"
    assert recovery["description"] == "Prévu : 200 m"

def test_lap_manual_keeps_step_orders_and_targets():
    plain = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x")
    lap = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x", lap_manual=True)
    assert shape_orders(lap) == shape_orders(plain)  # stepOrder et targetType identiques partout

def test_lap_manual_ignored_without_repeat():
    assert session_to_workout_json(EF_HR_SESSION, ZONES, name="x", lap_manual=True) == \
        session_to_workout_json(EF_HR_SESSION, ZONES, name="x")
```

`shape_orders` : petite aide locale au test, qui parcourt les étapes récursivement et renvoie
`[(stepOrder, targetType, targetValueOne, targetValueTwo)]`.

Format de la note : distance → `"{d} m"`. Durée → `"{s} s"` sous 60 s, `"{m} min"` si la durée tombe sur
une minute ronde, sinon `"{m} min {ss:02d}"` (75 s → `"1 min 15"`). Si l'étape a une zone, on ajoute
`" en {zone}"`. Exemple de test : récup de 75 s en Z1 → `"Prévu : 1 min 15 en Z1"`. Ajoute ce cas comme
test paramétré de la note.

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**
  `pytest tests/export/test_garmin_workout.py -k lap_manual -v` → FAIL (`unexpected keyword argument 'lap_manual'`)

- [ ] **Étape 3 : implémenter**
  - `_END_LAP = {"conditionTypeId": 1, "conditionTypeKey": "lap.button"}`.
  - `_step(step, order, zones, *, lap: bool)`.
  - `session_to_workout_json` calcule `lap = lap_manual and any(isinstance(s, RepeatSpec) for s in session.steps)`
    et le passe à `_step`.
  - `_step` applique la fin au bouton Lap quand `lap` est vrai et que `step.kind in ("warmup", "recovery")`.

- [ ] **Étape 4 : lancer les tests et vérifier qu'ils passent**
  `pytest tests/export -v` → tout PASS (les tests existants sans option ne bougent pas).

- [ ] **Étape 5 : commit** `feat(export): fin d'étape au bouton Lap pour échauffement et récups`

---

### Tâche 2 : enregistrement sur la séance, envoi et renvois

**Fichiers :**
- Modifier : `coach/plan/models.py` (`Session.lap_manual: bool = False`)
- Modifier : `coach/plan/repo.py` (`SCHEMA_VERSION = 6`, `add_columns("session", {"lap_manual": "BOOLEAN NOT NULL DEFAULT 0"})`)
- Modifier : `coach/services/garmin_export.py` (`export_session`, `_upload_and_schedule`)
- Modifier : `coach/services/rezone.py` (`needs_resend`)
- Modifier : `coach/api/app.py` (corps de `POST /sessions/{id}/export`)
- Modifier : `web/src/lib/turso/db.ts` (`KNOWN_SCHEMA = 6`) et `web/src/lib/turso/db.test.ts` (seuil 6 → 7 dans le test `schema_too_new`)
- Tests : `tests/services/test_garmin_export.py`, `tests/plan/test_repo.py`, `tests/api/test_app.py`, `tests/services/test_rezone.py`

**Interfaces :**
- Consomme : `session_to_workout_json(..., lap_manual=...)` (tâche 1)
- Produit :
  - `export_session(repo, garmin, session_id: int, d: date, *, lap_manual: bool = False) -> list[str]`
  - `POST /api/sessions/{id}/export` avec le corps `{"date": "YYYY-MM-DD", "lap_manual": bool}` (`lap_manual` facultatif, `false` par défaut)

- [ ] **Étape 1 : écrire les tests qui échouent**
  - `test_export_lap_manual_stored_and_sent` : la séance `session_w3` reçoit des étapes avec répétition
    (via `repo.update` sur `steps_json`, ou une factory équivalente). Après
    `export_session(..., lap_manual=True)` : `repo.session(id).lap_manual is True`, et le workout dans
    `fake_garmin.workouts` contient `"lap.button"`.
  - `test_export_defaults_to_timed` : un export sans l'option → `lap_manual is False`, et pas de `"lap.button"`.
  - `test_apply_proposal_keeps_lap_manual` : une séance exportée en Lap reçoit une proposition `modify`
    dont les étapes ont une répétition. Le nouveau workout envoyé contient `"lap.button"`, et
    `lap_manual` reste `True`.
  - `test_retry_keeps_lap_manual` : `_sync` (passage par `retry`) sur une séance Lap en `sync_error`
    renvoie un workout avec `"lap.button"`.
  - `test_lap_session_not_resent_without_zone_change` (rezone) : sur une séance Lap exportée, sans
    changement de zones, `needs_resend` vaut `False`.
  - `test_migration_adds_session_lap_manual` (repo) : même modèle que `test_migration_adds_session_d_plus`
    (`DROP COLUMN lap_manual`, version 5). Après réouverture : `lap_manual is False` et
    `schema_version == {"v": 6}`.
  - API (`tests/api/test_app.py`, même style que les tests d'export existants) : un POST
    `{"date": ..., "lap_manual": true}` est enregistré. Un POST `{"date": ...}` seul répond 200, avec
    `lap_manual` à `False`.

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**
  `pytest tests/services/test_garmin_export.py tests/plan/test_repo.py tests/api/test_app.py tests/services/test_rezone.py -k "lap" -v` → FAIL

- [ ] **Étape 3 : implémenter**
  - Colonne et migration, puis `SCHEMA_VERSION = 6`, avec le commentaire `# 6 : lap manuel des séances`.
  - `export_session` affecte `session.lap_manual = lap_manual` avant `_upload_and_schedule`. La valeur
    n'est enregistrée que si l'envoi réussit : le `repo.update` existant suffit.
  - `_upload_and_schedule` passe `lap_manual=session.lap_manual`.
  - `needs_resend` passe `lap_manual=session.lap_manual` aux deux appels.
  - `apply_proposal` : ne rien changer (le champ n'est pas recopié, donc il est conservé). La conversion
    de vérification préalable peut rester sans option.
  - API : `class ExportBody(DateBody): lap_manual: bool = False`, utilisée par `post_export` seulement.
  - Turso : `KNOWN_SCHEMA = 6` et le test associé.

- [ ] **Étape 4 : lancer les tests et vérifier qu'ils passent**
  `pytest -q` → tout PASS. `cd web && npx vitest run src/lib/turso` → PASS.

- [ ] **Étape 5 : commit** `feat(export): option lap manuel enregistrée sur la séance`

---

### Tâche 3 : case à cocher dans la fenêtre d'envoi

**Fichiers :**
- Modifier : `web/src/lib/api.ts` (`exportSession`)
- Modifier : `web/src/components/ExportDialog.svelte`
- Test : `web/src/components/ExportDialog.test.ts`

**Interfaces :**
- Consomme : `POST /api/sessions/{id}/export` `{date, lap_manual}` (tâche 2)
- Produit : `api.exportSession(id: number, date: string, lapManual = false)`, qui poste `{ date, lap_manual: lapManual }`

- [ ] **Étape 1 : écrire les tests qui échouent**
  - `ExportDialog offers lap manuel for a session with repeats` : session avec
    `steps: [{ repeat: 10, steps: [...] }]`, en mode export. La case nommée
    `Lap manuel : échauffement et récups se terminent au bouton Lap` est visible et décochée. Après un
    clic sur la case puis sur « Envoyer », le corps du POST vaut
    `{ date: "2026-11-12", lap_manual: true }`.
  - `ExportDialog hides lap manuel without repeats` : `session` (étapes vides) → `queryByRole("checkbox")` est `null`.
  - `ExportDialog hides lap manuel when moving` : session avec répétitions, en `mode: "move"` → pas de case.
  - Mettre à jour le test existant « re-checks on change then exports » : le corps attendu devient
    `{ date: "2026-11-14", lap_manual: false }`.

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**
  `cd web && npx vitest run src/components/ExportDialog.test.ts` → FAIL

- [ ] **Étape 3 : implémenter**
  - Ajouter `let lapManual = $state(false)`.
  - Ajouter `const hasRepeats = $derived(session.steps.some((s) => "repeat" in s))`.
  - Afficher la case (un `<label>` qui entoure un `<input type="checkbox" bind:checked={lapManual}>`)
    sous le choix du jour, seulement si `mode === "export" && hasRepeats`.
  - Dans `submit`, appeler `api.exportSession(session.id, date, lapManual)`.

- [ ] **Étape 4 : lancer les tests et vérifier qu'ils passent**
  `cd web && npx vitest run && npx svelte-check` → PASS, sans nouvelle erreur.

- [ ] **Étape 5 : commit** `feat(web): case lap manuel dans la fenêtre d'envoi`
