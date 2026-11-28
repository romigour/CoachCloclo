# Prédicteur de temps (forme du moment) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Le prédicteur de Stats > Progression part du résultat le plus récent au lieu de recopier les records.

**Architecture:** `predictions()` (web/src/lib/stats/predict.ts) choisit une seule référence, la plus récente, et en déduit les quatre distances par Riegel. La carte de `Progress.svelte` distingue la ligne de la référence des lignes prédites.

**Tech Stack:** TypeScript, Svelte 5, Vitest, Testing Library.

**Spec:** `docs/superpowers/specs/2026-11-28-predicteur-forme-du-moment-design.md`

## Global Constraints

- Riegel, exposant 1,06 (inchangé).
- Rapport de distance maximal : **4,5** (au lieu de 4).
- Références : compétitions sur route et records Garmin de moins d'un an (inchangé).
- Choix de la référence : date la plus récente ; à date égale, `source: "race"` avant `"record"`.
- Pas de repli sur une référence plus ancienne.
- Libellés en français, avec accents.

## Review Focus

- Deux compétitions le même jour : un ordre stable (la première de la liste) suffit, pas de plantage.
- Référence unique sur marathon : 10 km et semi prédits, 5 km absent (rapport 8,4).
- Référence plus récente mais plus lente qu'un record plus ancien : c'est elle qui gagne, voulu par la spec (forme du moment).
- `predictionText` reste « <dernière distance> : environ … aujourd'hui », ce qui peut être le temps réel de la référence si elle est sur la plus longue distance prédite : acceptable.
- Liste vide : `predictions([])` renvoie `[]` (test existant gardé).

---

### Task 1: `predictions()` part de la référence la plus récente

**Files:**
- Modify: `web/src/lib/stats/predict.ts:6-41`
- Test: `web/src/lib/stats/predict.test.ts`

**Interfaces:**
- Produces: `predictions(refs: Reference[]): Prediction[]` (signature inchangée) ; toutes les `Prediction` renvoyées partagent le même `from`. Sur la catégorie de la référence, `timeS === from.timeS`.

- [ ] **Step 1: Remplacer les tests de `describe("predictions")`**

Garder « Riegel depuis 10 km en 3000 s » et « vide sans référence ». Remplacer les trois autres par :

```ts
it("limite à 4,5 : 10 km → marathon prédit, 5 km → marathon exclu", () => {
  expect(byCat([ref("10k", 3000)], "marathon")!.timeS).toBeCloseTo(3000 * 4.2195 ** 1.06, 0);
  expect(byCat([ref("5k", 1300)], "marathon")).toBeUndefined();
  expect(byCat([ref("marathon", 14000)], "5k")).toBeUndefined();
});
it("la plus récente, même plus éloignée en distance", () => {
  const refs = [ref("10k", 3000, "2026-03-01"), ref("half", 6000, "2026-09-01")];
  expect(byCat(refs, "10k")!.from.category).toBe("half");
  expect(byCat(refs, "10k")!.timeS).not.toBe(3000);
});
it("une seule référence pour toutes les distances", () => {
  const list = predictions([ref("5k", 1300, "2026-05-01"), ref("10k", 2800, "2026-08-01"), ref("half", 6000, "2026-02-01")]);
  expect(new Set(list.map((p) => p.from.category))).toEqual(new Set(["10k"]));
});
it("à date égale, la compétition avant le record", () => {
  const race: Reference = { ...ref("10k", 3100), source: "race" };
  expect(byCat([ref("5k", 1300), race], "half")!.from.source).toBe("race");
  expect(byCat([race, ref("5k", 1300)], "half")!.from.source).toBe("race");
});
```

- [ ] **Step 2: Lancer les tests, vérifier l'échec**

Run: `cd web && npx vitest run src/lib/stats/predict.test.ts`
Expected: FAIL sur « limite à 4,5 », « la plus récente… », « une seule référence… », « à date égale… ».

- [ ] **Step 3: Implémenter**

`MAX_RATIO = 4.5`. Dans `predictions`, trier une copie de `refs` par `b.date.localeCompare(a.date)`, puis race avant record ; prendre la première comme `from` ; pour chaque catégorie dont `Math.abs(Math.log(CATEGORY_M[category] / CATEGORY_M[from.category])) <= Math.log(MAX_RATIO)`, calculer le temps de Riegel. Mettre à jour le commentaire de la fonction (« depuis la référence la plus récente »).

- [ ] **Step 4: Lancer les tests, vérifier le succès**

Run: `cd web && npx vitest run src/lib/stats/predict.test.ts src/lib/stats/insights.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/stats/predict.ts web/src/lib/stats/predict.test.ts docs/superpowers
git commit -m "fix(stats): prédicteur depuis le résultat le plus récent"
```

### Task 2: carte « Prédicteur de temps »

**Files:**
- Modify: `web/src/components/stats/views/Progress.svelte:194-210`
- Test: `web/src/routes/Stats.test.ts:375-383`

**Interfaces:**
- Consumes: `predictions()` de la Task 1 ; la référence se reconnaît à `p.category === p.from.category`.

- [ ] **Step 1: Adapter le test « Progression : le prédicteur ignore la période et cite sa référence »**

Avec une seule compétition 10 km en 42:00 le 20 sept. 2026 :

```ts
expect(p.getByText("42:00")).toBeInTheDocument();
expect(p.getByText("ta référence, le 20 sept. 2026")).toBeInTheDocument();
expect(p.getAllByText(/d'après 10 km en 42:00, 20 sept\. 2026/).length).toBe(3); // 5 km, semi, marathon
expect(p.getByText("Marathon")).toBeInTheDocument();
```

et un `getByText` sur le nouveau sous-titre : `"Formule de Riegel, depuis ta course ou ton record le plus récent (moins d'un an), quelle que soit la période"`.

- [ ] **Step 2: Lancer, vérifier l'échec**

Run: `cd web && npx vitest run src/routes/Stats.test.ts -t "prédicteur"`
Expected: FAIL (« ta référence » introuvable).

- [ ] **Step 3: Implémenter**

Dans la ligne `.meta` : si `p.category === p.from.category`, afficher `ta référence, le {fmtDay(p.from.date)}`, sinon le texte actuel. Remplacer le sous-titre par le texte du Step 1.

- [ ] **Step 4: Lancer toute la suite web**

Run: `cd web && npx vitest run && npm run build`
Expected: tests PASS, build sans erreur.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/stats/views/Progress.svelte web/src/routes/Stats.test.ts
git commit -m "fix(web): la carte du prédicteur montre sa référence"
```
