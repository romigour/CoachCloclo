# Retouches calendrier sombre et tuile Garmin : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** inverser deux couleurs du calendrier de régularité en mode sombre, et compacter la tuile Garmin de la barre latérale.

**Architecture :** le calcul des tranches de couleur du calendrier sort dans une fonction pure de `lib/stats/consistency.ts`, testable sans CSS. Comme jsdom ne résout pas les variables CSS, on ne peut pas le tester dans le composant. La tuile Garmin est un changement de balisage et de CSS dans `Sidebar.svelte` et `app.css`.

**Tech Stack :** Svelte 5 (runes), TypeScript, ECharts, Vitest et Testing Library (jsdom). Commandes lancées depuis `web/`.

**Spec :** `docs/superpowers/specs/2026-11-28-stats-garmin-visual-tweaks-design.md`

## Contraintes globales

- Mode clair du calendrier inchangé : couleurs `z[1]`, `z[2]`, `z[3]`, `z[4]`.
- Mode sombre du calendrier : couleurs `z[1]`, `z[4]`, `z[3]`, `z[2]`.
- La rampe `--z1` … `--z5` de `app.css` n'est pas modifiée.
- Nom accessible du bouton : « Synchroniser » au repos, « Synchronisation… » pendant la synchro.
- Texte de dernière synchro : 12 px.
- États Garmin autres que `ok` : inchangés.

## Points de vigilance

- Changement de thème pendant que la page Stats est ouverte : le calendrier doit se recolorer. `pieces` doit dépendre de `effectiveScheme()`, ce que `themeColors()` fait déjà.
- Libellé Garmin long (« Connexion Garmin requise ») : pas de bouton dans cet état, donc la ligne d'en-tête ne doit pas casser la mise en page actuelle.
- Synchro en cours : bouton désactivé, `aria-busy`, icône qui tourne. Le test existant `App.test.ts:711` couvre déjà le nom « Synchronisation… » et l'état désactivé.
- Sans `lastSync` (première synchro pas encore faite) : la ligne méta est absente, et l'en-tête avec le bouton suffit.
- Lecteurs d'écran : le bouton icône sans texte doit garder un nom. C'est couvert par le test du Task 2.

---

### Task 1 : couleurs du calendrier selon le thème

**Files :**
- Modify : `web/src/lib/stats/consistency.ts` (nouvel export)
- Modify : `web/src/components/stats/ConsistencyCalendar.svelte:53-62`
- Test : `web/src/lib/stats/consistency.test.ts`

**Interfaces :**
- Produit : `export type CalendarPiece = { min: number; max?: number; label: string; color: string }` et `export function calendarPieces(zones: string[], scheme: "light" | "dark"): CalendarPiece[]`. `zones` est le tableau `themeColors().zones` (`--z1` … `--z5`, indices 0 à 4).

- [ ] **Step 1 : écrire le test qui échoue**, dans `consistency.test.ts`.

```ts
describe("calendarPieces", () => {
  const z = ["z1", "z2", "z3", "z4", "z5"];
  it("clair : rampe dans l'ordre", () => {
    expect(calendarPieces(z, "light").map((p) => [p.label, p.color])).toEqual([
      ["< 30 min", "z2"], ["30 à 59 min", "z3"], ["1 h à 1 h 30", "z4"], ["≥ 1 h 30", "z5"],
    ]);
  });
  it("sombre : 30 à 59 min et ≥ 1 h 30 échangés", () => {
    expect(calendarPieces(z, "dark").map((p) => [p.label, p.color])).toEqual([
      ["< 30 min", "z2"], ["30 à 59 min", "z5"], ["1 h à 1 h 30", "z4"], ["≥ 1 h 30", "z3"],
    ]);
  });
  it("bornes inchangées", () => {
    expect(calendarPieces(z, "dark").map((p) => [p.min, p.max])).toEqual([[0, 29], [30, 59], [60, 89], [90, undefined]]);
  });
});
```

- [ ] **Step 2 : vérifier qu'il échoue.** Lancer `npx vitest run src/lib/stats/consistency.test.ts`. Attendu : FAIL, car `calendarPieces` n'est pas exporté.

- [ ] **Step 3 : implémenter `calendarPieces`** dans `consistency.ts`. Reprendre les bornes et libellés actuels de `ConsistencyCalendar.svelte:57-60`. En sombre, échanger les couleurs des tranches 30 à 59 min et ≥ 1 h 30. Ajouter un commentaire d'une ligne : en sombre, la rampe va du foncé au clair, et le calendrier garde « plus long = plus foncé », comme en clair.

- [ ] **Step 4 : brancher le composant.** Dans `ConsistencyCalendar.svelte`, `pieces = $derived(calendarPieces(themeColors().zones, effectiveScheme()))`, avec `effectiveScheme` importé de `../../lib/theme.svelte`. Remplacer le commentaire de la ligne 53.

- [ ] **Step 5 : vérifier.** Lancer `npx vitest run src/lib/stats src/routes/Stats.test.ts`, puis `npm run build` (le projet n'a pas de svelte-check). Attendu : tout passe et le build réussit.

- [ ] **Step 6 : commit.** `fix(web): calendrier de régularité, couleurs 30-59 min et ≥ 1 h 30 inversées en sombre`

### Task 2 : tuile Garmin compacte

**Files :**
- Modify : `web/src/components/Sidebar.svelte:67-83`
- Modify : `web/src/app.css:130-131` (règles `.garmin-box`)
- Test : `web/src/components/Sidebar.test.ts`

**Interfaces :** aucune nouvelle. Les props de `Sidebar` sont inchangées.

- [ ] **Step 1 : écrire les tests qui échouent**, dans `Sidebar.test.ts`.

```ts
test("connecté : bouton icône dans l'en-tête, nommé Synchroniser", () => {
  render(Sidebar, { route: "week", status, garmin: "ok", lastSync: new Date(2026, 10, 28, 15, 5) });
  const button = screen.getByRole("button", { name: "Synchroniser" });
  expect(button.textContent?.trim()).toBe("");
  expect(button.getAttribute("title")).toBe("Synchroniser");
  expect(button.closest(".garmin-head")).not.toBeNull();
  expect(screen.getByText("Dernière synchro à 15:05")).toBeVisible();
});

test("synchro en cours : nom, désactivé, icône qui tourne", () => {
  render(Sidebar, { route: "week", status, garmin: "ok", syncing: true });
  const button = screen.getByRole("button", { name: "Synchronisation…" });
  expect(button).toBeDisabled();
  expect(button.getAttribute("aria-busy")).toBe("true");
  expect(button.classList.contains("spinning")).toBe(true);
});
```

- [ ] **Step 2 : vérifier qu'ils échouent.** Lancer `npx vitest run src/components/Sidebar.test.ts`. Attendu : FAIL (texte non vide, pas de `.garmin-head`).

- [ ] **Step 3 : modifier le balisage.** Envelopper le point, le libellé et (si `garmin === "ok"`) le bouton dans `<div class="garmin-head">`. Le bouton porte `class="icon-btn"`, `class:spinning={syncing}`, `aria-label` et `title` égaux au libellé, et contient seulement `<Icon name="sync" size={15} />`. La ligne `.meta` reste sous l'en-tête. Le lien « Se connecter » ne bouge pas.

- [ ] **Step 4 : modifier le CSS** dans `app.css`, à côté des règles `.garmin-box` :
  - `.garmin-box` : `gap: 6px`.
  - `.garmin-head` : flex, `align-items: center`, `justify-content: space-between`, `gap: 8px`.
  - `.garmin-box .meta` : `font-size: 12px`.
  - `.garmin-box .icon-btn` : carré de 28 px, `padding: 0`, contenu centré.
  - `.garmin-box .icon-btn.spinning svg` : `animation: spin 0.9s linear infinite`, en réutilisant `@keyframes spin`.

  Avant d'écrire, regarder le style `button` de base dans `app.css` pour aligner bordure, fond et survol.

- [ ] **Step 5 : vérifier.** Lancer `npx vitest run src/components/Sidebar.test.ts src/App.test.ts src/readonly.test.ts`. Attendu : tout passe. `App.test.ts` cherche le bouton par son nom « Synchroniser » ou « Synchronisation… ».

- [ ] **Step 6 : contrôle visuel.** Lancer l'app et regarder la tuile en clair et en sombre, au repos et pendant une synchro, ainsi que le calendrier en sombre.

- [ ] **Step 7 : commit.** `fix(web): tuile Garmin compacte, synchro en bouton icône`

### Task 3 : vérification finale

- [ ] Lancer `npm test` depuis `web/`. Attendu : toute la suite passe.
