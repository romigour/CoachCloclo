# Générer un parcours depuis une séance — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un bouton « Générer un parcours » sur la carte de séance ouvre la page Parcours avec la distance estimée et le dénivelé de la séance déjà réglés.

**Architecture:** Un module pur `web/src/lib/sessionRoute.ts` estime la distance d'une séance et lit/écrit un « bon de commande » en `sessionStorage`. `SessionCard.svelte` l'écrit puis ouvre `#/parcours` ; `Parcours.svelte` le consomme au montage et règle le formulaire, dont le dénivelé devient pilotable (`$bindable`).

**Tech Stack:** Svelte 5 (runes), TypeScript, Vitest + @testing-library/svelte. Tests : `npm test` depuis `web/`.

**Spec:** `docs/superpowers/specs/2026-12-02-parcours-depuis-seance-design.md`

## Global Constraints

- Libellé du bouton : `Générer un parcours`.
- Bouton seulement si `session.sport === "run"` et `session.target_kind === "pace"`, et jamais en lecture seule (`READONLY` ou `readonly`).
- Bouton masqué si la distance n'est pas estimable (`estimateDistanceKm` renvoie `null`).
- Distance : arrondie au 0,5 km, bornée à 3–60 km.
- Dénivelé : « Plat » si `d_plus_m` vaut `null`, `undefined` ou `0` ; sinon « Cible » avec `d_plus_m`.
- Le départ mémorisé (`localStorage` `parcours.start`) n'est pas touché.
- Le bon de commande est lu une seule fois puis effacé ; clé `sessionStorage` : `parcours.prefill`.

## Review Focus

- Séance avec des propositions déjà affichées (génération terminée en `sessionStorage`) : le formulaire s'affiche quand même, prérempli → test dans la tâche 2.
- Séance dont une étape en durée a une zone absente des allures (ex. zone FC seule) : pas de bouton → test dans la tâche 1 (`null`) et la tâche 3.
- Séance très courte ou très longue : distance bornée à 3 ou 60 km, jamais un formulaire en erreur → test dans la tâche 1.
- Séance terminée (`status: "done"`) ou manquée : le bouton reste visible → test dans la tâche 3.
- Bon de commande illisible (JSON corrompu) : la page s'ouvre normalement, sans erreur → test dans la tâche 1.

---

### Task 1: Estimation de la distance et bon de commande

**Files:**
- Create: `web/src/lib/sessionRoute.ts`
- Test: `web/src/lib/sessionRoute.test.ts`

**Interfaces:**
- Produces:
  - `export type RoutePrefill = { distance_km: number; d_plus_m: number | null }`
  - `export function estimateDistanceKm(steps: (Step | StepGroup)[], zones: Zones | null): number | null`
  - `export function savePrefill(p: RoutePrefill): void`
  - `export function takePrefill(): RoutePrefill | null` — lit puis efface la clé `parcours.prefill` ; `null` si absente, illisible ou stockage indisponible.

- [ ] **Step 1: Write the failing tests**

```ts
import { beforeEach, expect, test } from "vitest";
import type { Zones } from "./api";
import { estimateDistanceKm, savePrefill, takePrefill } from "./sessionRoute";

const ZONES: Zones = {
  pace: { récup: [390, 435], EF: [360, 396], VMA: [264, 279] },
  hr: { Z2: [134, 148] }, source: [],
};

test("somme durées à l'allure du milieu de zone et distances, arrondie au 0,5 km", () => {
  const steps = [
    { kind: "warmup", duration_s: 1200, zone: "EF" },
    { repeat: 6, steps: [{ kind: "active", distance_m: 1000, zone: "VMA" }, { kind: "recovery", duration_s: 120, zone: "récup" }] },
    { kind: "cooldown", duration_s: 600, zone: "EF" },
  ] as const;
  expect(estimateDistanceKm([...steps] as never, ZONES)).toBe(12.5); // 3,17 + 6×1,29 + 1,59
});

test("bornée à 3–60 km", () => {
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "EF" }], ZONES)).toBe(3);
  expect(estimateDistanceKm([{ kind: "active", duration_s: 6 * 3600, zone: "EF" }], ZONES)).toBe(60);
});

test("null quand une étape en durée n'a pas d'allure connue, sans zones ou sans étapes", () => {
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "Z2" }], ZONES)).toBeNull();
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: null }], ZONES)).toBeNull();
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "EF" }], null)).toBeNull();
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "EF" }], { ...ZONES, pace: null })).toBeNull();
  expect(estimateDistanceKm([], ZONES)).toBeNull();
});

test("une séance tout en distance n'a pas besoin des zones", () => {
  expect(estimateDistanceKm([{ kind: "active", distance_m: 8000, zone: null }], null)).toBe(8);
});

beforeEach(() => sessionStorage.clear());

test("bon de commande lu une seule fois", () => {
  savePrefill({ distance_km: 12.5, d_plus_m: 150 });
  expect(takePrefill()).toEqual({ distance_km: 12.5, d_plus_m: 150 });
  expect(takePrefill()).toBeNull();
});

test("bon de commande illisible : null, et effacé", () => {
  sessionStorage.setItem("parcours.prefill", "{oups");
  expect(takePrefill()).toBeNull();
  expect(sessionStorage.getItem("parcours.prefill")).toBeNull();
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/lib/sessionRoute.test.ts` (depuis `web/`)
Expected: FAIL, module `./sessionRoute` introuvable.

- [ ] **Step 3: Implement `web/src/lib/sessionRoute.ts`**

Par étape (groupes dépliés × `repeat`) : `distance_m` si présent ; sinon `duration_s` ÷ ((borne1 + borne2) / 2) de `zones.pace[zone]` ; étape sans l'un ni l'autre, ou en durée sans allure → `null` pour toute la séance. Total en km, `Math.round(km * 2) / 2`, puis `Math.min(60, Math.max(3, …))`. `savePrefill` / `takePrefill` en `try/catch` comme les helpers de `routes/Parcours.svelte`.

- [ ] **Step 4: Run to verify it passes**

Run: `npx vitest run src/lib/sessionRoute.test.ts`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/sessionRoute.ts web/src/lib/sessionRoute.test.ts
git commit -m "feat(parcours): distance estimée d'une séance et bon de commande"
```

---

### Task 2: La page Parcours consomme le bon de commande

**Files:**
- Modify: `web/src/components/parcours/RouteForm.svelte` (props + `elevation`/`dPlus` lignes 36-37)
- Modify: `web/src/routes/Parcours.svelte` (état ~l.66, `onMount` ~l.232, `<RouteForm>` ~l.289)
- Test: `web/src/routes/Parcours.test.ts`

**Interfaces:**
- Consumes: `takePrefill(): RoutePrefill | null` (tâche 1).
- Produces: `RouteForm` accepte `elevation = $bindable("flat")` et `dPlus = $bindable(150)` (mêmes valeurs par défaut qu'aujourd'hui).

- [ ] **Step 1: Write the failing tests** (dans `Parcours.test.ts`, avec les helpers existants)

```ts
test("bon de commande d'une séance : distance et D+ cible préremplis, départ mémorisé gardé", async () => {
  localStorage.setItem("parcours.start", JSON.stringify({ lat: 48.84, lon: 2.43 }));
  sessionStorage.setItem("parcours.prefill", JSON.stringify({ distance_km: 12.5, d_plus_m: 150 }));
  render(Parcours);
  await flush();
  expect(screen.getByLabelText(/Distance/)).toHaveValue(12.5);
  expect(screen.getByLabelText("Cible")).toBeChecked();
  expect(screen.getByLabelText(/D\+ visé/)).toHaveValue(150);
  expect(sessionStorage.getItem("parcours.prefill")).toBeNull();
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({
    start: { lat: 48.84, lon: 2.43 }, distance_km: 12.5, elevation: { mode: "target", d_plus_m: 150 },
  });
});

test("bon de commande sans D+ : Plat", async () => {
  sessionStorage.setItem("parcours.prefill", JSON.stringify({ distance_km: 8, d_plus_m: null }));
  render(Parcours);
  await flush();
  expect(screen.getByLabelText("Plat")).toBeChecked();
});

test("bon de commande avec des propositions affichées : le formulaire s'ouvre quand même", async () => {
  sessionStorage.setItem("parcours.job", "j1"); // states = done([p1,p2,p3]) par défaut
  sessionStorage.setItem("parcours.prefill", JSON.stringify({ distance_km: 10, d_plus_m: 0 }));
  render(Parcours);
  await flush();
  expect(generateButton()).toBeVisible();
  expect(screen.getByRole("button", { name: /Revenir aux 3 propositions/ })).toBeVisible();
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/routes/Parcours.test.ts`
Expected: les 3 nouveaux tests FAIL (distance 10 par défaut, etc.) ; les autres PASS.

- [ ] **Step 3: Implement**

- `RouteForm.svelte` : `elevation` et `dPlus` passent de `$state` à props `$bindable` (types inchangés).
- `Parcours.svelte` : états `elevation` / `dPlus` liés par `bind:` au formulaire. Dans `onMount`, **avant** la reprise du job sauvegardé : `takePrefill()` ; si présent → `kind = "loop"`, `distance = distance_km`, `elevation`/`dPlus` selon la règle des Global Constraints, `editing = true`.

- [ ] **Step 4: Run to verify it passes**

Run: `npx vitest run src/routes/Parcours.test.ts`
Expected: PASS (tous).

- [ ] **Step 5: Commit**

```bash
git add web/src/components/parcours/RouteForm.svelte web/src/routes/Parcours.svelte web/src/routes/Parcours.test.ts
git commit -m "feat(parcours): formulaire prérempli depuis une séance"
```

---

### Task 3: Bouton « Générer un parcours » sur la carte de séance

**Files:**
- Modify: `web/src/components/SessionCard.svelte` (snippet `actionButtons` l.137-150, zone d'actions l.206-292)
- Test: `web/src/components/SessionCard.test.ts`

**Interfaces:**
- Consumes: `estimateDistanceKm`, `savePrefill` (tâche 1) ; `currentZones()` de `../lib/zones.svelte`.

- [ ] **Step 1: Write the failing tests**

Dans `SessionCard.test.ts`, piloter les zones par un mock hissé, `null` par défaut pour ne pas changer les tests existants :

```ts
const z = vi.hoisted(() => ({ zones: null as Zones | null }));
vi.mock("../lib/zones.svelte", () => ({ currentZones: () => z.zones }));
afterEach(() => { z.zones = null; sessionStorage.clear(); location.hash = ""; });

const ZONES: Zones = { pace: { EF: [360, 396] }, hr: { Z2: [134, 148] }, source: [] };
const ef = (over: Partial<Session> = {}): Session =>
  ({ ...session, status: "todo", steps: [{ kind: "active", duration_s: 3600, zone: "EF" }], d_plus_m: 150, ...over });
const routeButton = () => screen.queryByRole("button", { name: "Générer un parcours" });

test("Générer un parcours écrit le bon de commande et ouvre la page Parcours", async () => {
  z.zones = ZONES;
  stubApi();
  render(SessionCard, { session: ef(), weekMonday: "2026-11-09" });
  await fireEvent.click(routeButton()!);
  expect(JSON.parse(sessionStorage.getItem("parcours.prefill")!)).toEqual({ distance_km: 9.5, d_plus_m: 150 });
  expect(location.hash).toBe("#/parcours");
});

test("Générer un parcours visible aussi pour une séance terminée", () => {
  z.zones = ZONES;
  stubApi();
  render(SessionCard, { session: ef({ status: "done" }), weekMonday: "2026-11-09" });
  expect(routeButton()).toBeVisible();
});

test.each([
  ["vélo", { sport: "bike" as const }],
  ["pilotée à la FC", { target_kind: "hr" as const }],
  ["zone sans allure", { steps: [{ kind: "active" as const, duration_s: 600, zone: "Z2" }] }],
])("pas de bouton Générer un parcours : %s", (_, over) => {
  z.zones = ZONES;
  stubApi();
  render(SessionCard, { session: ef(over), weekMonday: "2026-11-09" });
  expect(routeButton()).toBeNull();
});

test("pas de bouton Générer un parcours en lecture seule", () => {
  z.zones = ZONES;
  render(SessionCard, { session: ef(), weekMonday: "2026-11-09", readonly: true });
  expect(routeButton()).toBeNull();
});
```

(3600 s ÷ 378 s/km = 9,52 km → 9,5.)

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/components/SessionCard.test.ts`
Expected: les nouveaux tests positifs FAIL (bouton introuvable) ; les existants PASS.

- [ ] **Step 3: Implement**

- `routeKm = $derived(session.sport === "run" && session.target_kind === "pace" ? estimateDistanceKm(session.steps, currentZones()) : null)`.
- Snippet `routeButton` : `<button onclick={…} disabled={busy}>Générer un parcours</button>` si `routeKm != null` ; au clic `savePrefill({ distance_km: routeKm, d_plus_m: session.d_plus_m ?? null })` puis `location.hash = "#/parcours"`.
- Rendu en tête de `actionButtons`. Quand ni le rendu en ligne (grand format) ni la barre `.actions` du bas n'affichent `actionButtons` (séance `done`/`missed`, ou grand format rattaché…), afficher `routeButton` seul dans une `<div class="actions">`, toujours sous `!READONLY && !readonly`.

- [ ] **Step 4: Run all front tests**

Run: `npm test` (depuis `web/`)
Expected: PASS, aucune régression.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/SessionCard.svelte web/src/components/SessionCard.test.ts
git commit -m "feat(semaine): bouton Générer un parcours sur la carte de séance"
```
