# Curseur partagé carte ↔ profil d'altitude : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objectif :** sur la page Parcours, le survol du profil d'altitude affiche un point sur la carte, et le survol du tracé choisi sur la carte place le curseur du profil.

**Architecture :** `Parcours.svelte` porte un unique `hoverKm: number | null`, exprimé en km du profil.
- Le profil reçoit ce km et l'émet, en passant par deux nouvelles props facultatives d'`EChart`.
- La carte reçoit et émet une distance en mètres le long de `geometry`.
- La page convertit l'une dans l'autre en proportion.
- Les calculs géométriques sont des fonctions pures dans `lib/parcours.ts`.

**Tech Stack :** Svelte 5 (runes), ECharts (via `EChart.svelte`), Leaflet 1.9.4, Vitest + Testing Library. Tous les tests se lancent avec `npm test` depuis `web/`.

**Spec :** `docs/superpowers/specs/2026-12-03-curseur-carte-profil-design.md`

## Contraintes globales

- Le seuil de proximité au tracé sur la carte est de **15 px** (pixels écran).
- Un clic sur la carte place toujours le départ ou l'arrivée (`onpick`), même près du tracé : le tracé reste `interactive: false`.
- La carte ne recentre ni ne rezoome pendant le survol. Le marqueur vit dans sa propre couche : le `$effect` qui redessine tout ne doit pas dépendre du curseur.
- Toutes les nouvelles props sont facultatives. Sans elles, `EChart`, `ElevationProfile` et `RouteMap` se comportent exactement comme avant (page Course, statistiques).
- Seul le tracé choisi est concerné. `hoverKm` repasse à `null` quand on change de proposition.
- Correspondance des distances : `m = km / profilTotalKm × longueurGeometryM`, et l'inverse.
- Les commentaires et les messages de commit sont en français, comme dans le reste du dépôt.

## Points à surveiller en relecture

- **Boucle de rétroaction sur le profil.** Un survol du graphique émet un km, qui revient en `cursorKm`. Le profil ne doit pas se re-piloter lui-même pendant que la souris est dessus, sinon l'infobulle saute ou clignote. Test : Task 3, « ne re-pilote pas le curseur pendant un survol local ».
- **Profil sans altitude** (`profile` vide ou `null`) ou tracé de moins de 2 points. Aucune erreur, aucun marqueur, `null` émis. Tests : Task 1 (`nearestOnLine` sur une ligne de 1 point) et Task 3 (`profile` vide).
- **Km hors bornes.** Un km au-delà de la fin du profil ne doit pas faire disparaître le point. Un km au-delà de la fin du tracé est ramené à la fin. Test : Task 1, `profileKmToM` borne le résultat à la longueur du tracé.
- **Changement de proposition pendant un survol.** Le point de l'ancien tracé ne doit pas rester affiché. Test : Task 4.
- **Tracé avec des segments de longueur nulle** (points dupliqués). La projection ne doit produire aucun `NaN`. Test : Task 1.

---

### Task 1 : calculs de position le long du tracé

**Fichiers :**
- Modifier : `web/src/lib/parcours.ts`
- Tester : `web/src/lib/parcours.test.ts`

**Interfaces :**
- Produit :
  - `nearestOnLine(line: [number, number][], p: [number, number]): { dist: number; seg: number; t: number } | null`. La fonction travaille en coordonnées planes (pixels). `seg` est l'indice du point de départ du segment le plus proche, `t` est compris dans [0, 1] et `dist` est la distance plane. Elle renvoie `null` si la ligne a moins de 2 points.
  - `alongM(geometry: [number, number][], seg: number, t: number): number` renvoie la distance haversine cumulée jusqu'à `seg`, plus `t ×` la longueur du segment `seg`.
  - `lengthM(geometry: [number, number][]): number`
  - `profileKmToM(km: number, profileTotalKm: number, geometryM: number): number`, bornée à [0, geometryM]. Renvoie 0 si `profileTotalKm <= 0`.
  - `mToProfileKm(m: number, geometryM: number, profileTotalKm: number): number`, bornée à [0, profileTotalKm]. Renvoie 0 si `geometryM <= 0`.

- [ ] **Étape 1 : écrire les tests qui échouent** dans `parcours.test.ts` :

```ts
test("nearestOnLine projette sur le segment le plus proche", () => {
  const line: [number, number][] = [[0, 0], [10, 0], [10, 10]];
  expect(nearestOnLine(line, [4, 3])).toEqual({ dist: 3, seg: 0, t: 0.4 });
  expect(nearestOnLine(line, [12, 5])).toEqual({ dist: 2, seg: 1, t: 0.5 });
  expect(nearestOnLine(line, [-5, 0])).toEqual({ dist: 5, seg: 0, t: 0 });
});
test("nearestOnLine : moins de 2 points → null ; segment nul sans NaN", () => {
  expect(nearestOnLine([[1, 1]], [0, 0])).toBeNull();
  const r = nearestOnLine([[0, 0], [0, 0], [10, 0]], [5, 1])!;
  expect(r).toEqual({ dist: 1, seg: 1, t: 0.5 });
});
test("alongM et lengthM cumulent les distances haversine", () => {
  const g: [number, number][] = [[48.84, 2.43], [48.85, 2.44], [48.84, 2.43]];
  const d = distanceM(g[0], g[1]);
  expect(lengthM(g)).toBeCloseTo(2 * d, 6);
  expect(alongM(g, 1, 0.5)).toBeCloseTo(1.5 * d, 6);
  expect(alongM(g, 0, 0)).toBe(0);
});
test("conversion km du profil ↔ mètres du tracé, en proportion et bornée", () => {
  expect(profileKmToM(6.1, 12.2, 2000)).toBeCloseTo(1000, 6);
  expect(profileKmToM(20, 12.2, 2000)).toBe(2000);
  expect(profileKmToM(-1, 12.2, 2000)).toBe(0);
  expect(profileKmToM(3, 0, 2000)).toBe(0);
  expect(mToProfileKm(1000, 2000, 12.2)).toBeCloseTo(6.1, 6);
  expect(mToProfileKm(5000, 2000, 12.2)).toBe(12.2);
  expect(mToProfileKm(10, 0, 12.2)).toBe(0);
});
```

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**

Commande : `npx vitest run src/lib/parcours.test.ts`
Résultat attendu : FAIL. Les fonctions ne sont pas exportées.

- [ ] **Étape 3 : implémenter les cinq fonctions** dans `parcours.ts`, juste après `kmMarks`, avec un commentaire d'une ligne en français pour chacune. `nearestOnLine` utilise la projection orthogonale classique, avec `t` borné à [0, 1]. Pour un segment de longueur nulle, on prend `t = 0`. En cas d'égalité, le premier segment trouvé l'emporte (inégalité stricte `<`).

- [ ] **Étape 4 : relancer les tests et vérifier qu'ils passent**

Commande : `npx vitest run src/lib/parcours.test.ts`
Résultat attendu : PASS.

- [ ] **Étape 5 : commiter**

```bash
git add web/src/lib/parcours.ts web/src/lib/parcours.test.ts
git commit -m "feat(parcours): position d'un point le long du tracé et correspondance avec le profil"
```

---

### Task 2 : `EChart` expose et pilote le curseur d'axe

**Fichiers :**
- Modifier : `web/src/components/stats/EChart.svelte`
- Modifier : `web/src/test/EChartStub.svelte`
- Tester : `web/src/components/stats/EChart.test.ts`

**Interfaces :**
- Produit, deux nouvelles props facultatives d'`EChart` :
  - `onaxis?: (x: number | null) => void`. Sur l'événement `updateAxisPointer`, on émet `e.axesInfo[0]?.value` (un `number`) s'il existe. Sur `globalout`, on émet `null`.
  - `pointer?: { seriesIndex: number; dataIndex: number } | null`. Un `$effect` appelle `chart.dispatchAction({ type: "showTip", seriesIndex, dataIndex })` si la valeur est non nulle. Il appelle `{ type: "hideTip" }` quand la valeur passe d'un objet à `null`, et ne fait rien au montage si elle vaut `null`.
- Ce qui change dans `EChartStub.svelte` :
  - Il accepte `onaxis` et `pointer`.
  - Un événement DOM `echartaxis` (`detail: number | null`) appelle `onaxis`.
  - L'attribut `data-pointer` reçoit `JSON.stringify(pointer ?? null)`.

- [ ] **Étape 1 : écrire les tests qui échouent** dans `EChart.test.ts`. Ajouter `dispatchAction: vi.fn()` au faux `chart`. `chart.on` doit mémoriser les gestionnaires par nom d'événement, pour qu'on puisse les déclencher.

```ts
it("onaxis reçoit la valeur de l'axe au survol, puis null à la sortie", () => {
  const onaxis = vi.fn();
  render(EChart, { option: {}, label: "L", onaxis });
  handlers.updateAxisPointer({ axesInfo: [{ value: 3.25 }] });
  handlers.globalout({});
  expect(onaxis.mock.calls).toEqual([[3.25], [null]]);
});
it("pointer pilote showTip puis hideTip", async () => {
  const { rerender } = render(EChart, { option: {}, label: "L", pointer: null });
  expect(chart.dispatchAction).not.toHaveBeenCalled();
  await rerender({ option: {}, label: "L", pointer: { seriesIndex: 0, dataIndex: 4 } });
  expect(chart.dispatchAction).toHaveBeenLastCalledWith({ type: "showTip", seriesIndex: 0, dataIndex: 4 });
  await rerender({ option: {}, label: "L", pointer: null });
  expect(chart.dispatchAction).toHaveBeenLastCalledWith({ type: "hideTip" });
});
```

Remettre les mocks à zéro entre les tests (`beforeEach`), parce que le test existant compte les appels.

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**

Commande : `npx vitest run src/components/stats/EChart.test.ts`
Résultat attendu : FAIL. Les nouveaux tests échouent, le test existant passe toujours.

- [ ] **Étape 3 : implémenter les deux props dans `EChart.svelte` et mettre à jour `EChartStub.svelte`**

L'abonnement aux événements se fait dans `onMount`, comme pour `click`. Le `$effect` de `pointer` doit s'exécuter après celui de `setOption`, sinon `showTip` agit sur l'option précédente. Il suffit de le déclarer après.

- [ ] **Étape 4 : relancer tous les tests et vérifier qu'ils passent**

Commande : `npm test`
Résultat attendu : PASS. Les tests Stats et Course, qui utilisent le stub, ne bougent pas.

- [ ] **Étape 5 : commiter**

```bash
git add web/src/components/stats/EChart.svelte web/src/components/stats/EChart.test.ts web/src/test/EChartStub.svelte
git commit -m "feat(stats): EChart expose et pilote le curseur d'axe"
```

---

### Task 3 : `ElevationProfile` reçoit et émet le km survolé

**Fichiers :**
- Modifier : `web/src/components/race/ElevationProfile.svelte`
- Créer : `web/src/components/race/ElevationProfile.test.ts`. Il simule `EChart.svelte` avec `../../test/EChartStub.svelte`, sur le modèle de `Parcours.test.ts`.

**Interfaces :**
- Consomme : `onaxis` et `pointer` d'`EChart` (Task 2).
- Produit, deux nouvelles props facultatives :
  - `cursorKm?: number | null`
  - `onhover?: (km: number | null) => void`

  Règles :
  - `onaxis(x)` est relayé tel quel à `onhover`.
  - Un drapeau local `hovering` passe à vrai quand une valeur non nulle arrive, et à faux sur `null`.
  - Si `hovering` est faux et que `cursorKm` n'est pas nul, on passe `pointer = { seriesIndex: 0, dataIndex: i }` à `EChart`. `i` est l'indice du point de `profile` dont le km est le plus proche de `cursorKm`.
  - Dans tous les autres cas, `pointer = null`.

- [ ] **Étape 1 : écrire les tests qui échouent** :

```ts
const profile: [number, number][] = [[0, 50], [0.05, 52], [0.1, 55], [0.15, 53]];
const chart = () => screen.getByRole("img");

test("cursorKm venu de la carte pilote le point de profil le plus proche", () => {
  render(ElevationProfile, { profile, segments: [], stations: [], cursorKm: 0.11 });
  expect(chart().dataset.pointer).toBe(JSON.stringify({ seriesIndex: 0, dataIndex: 2 }));
});
test("sans cursorKm, aucun pilotage (page Course inchangée)", () => {
  render(ElevationProfile, { profile, segments: [], stations: [] });
  expect(chart().dataset.pointer).toBe("null");
});
test("le survol du graphique est relayé à onhover", async () => {
  const onhover = vi.fn();
  render(ElevationProfile, { profile, segments: [], stations: [], onhover });
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: 0.07 }));
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: null }));
  expect(onhover.mock.calls).toEqual([[0.07], [null]]);
});
test("ne re-pilote pas le curseur pendant un survol local", async () => {
  const { rerender } = render(ElevationProfile, { profile, segments: [], stations: [], onhover: () => {} });
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: 0.07 }));
  await rerender({ profile, segments: [], stations: [], cursorKm: 0.07, onhover: () => {} });
  expect(chart().dataset.pointer).toBe("null");
});
test("profil vide : pas d'erreur, pas de pilotage", () => {
  render(ElevationProfile, { profile: [], segments: [], stations: [], cursorKm: 1 });
  expect(chart().dataset.pointer).toBe("null");
});
```

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**

Commande : `npx vitest run src/components/race/ElevationProfile.test.ts`
Résultat attendu : FAIL.

- [ ] **Étape 3 : implémenter les deux props** dans `ElevationProfile.svelte`. Corriger au passage l'espace manquante dans `{height}label=` sur la ligne de `<EChart>`.

- [ ] **Étape 4 : relancer tous les tests et vérifier qu'ils passent**

Commande : `npm test`
Résultat attendu : PASS, y compris `Race.test.ts`.

- [ ] **Étape 5 : commiter**

```bash
git add web/src/components/race/ElevationProfile.svelte web/src/components/race/ElevationProfile.test.ts
git commit -m "feat(profil): le profil d'altitude reçoit et émet le km survolé"
```

---

### Task 4 : branchement carte ↔ profil sur la page Parcours

**Fichiers :**
- Modifier : `web/src/components/parcours/RouteMap.svelte`
- Modifier : `web/src/routes/Parcours.svelte` (vers les lignes 107, 376 et 406)
- Modifier : `web/src/test/RouteMapStub.svelte`
- Tester : `web/src/routes/Parcours.test.ts`

**Interfaces :**
- Consomme :
  - De la Task 1 : `nearestOnLine`, `alongM`, `lengthM`, `profileKmToM`, `mToProfileKm` et `pointAt` (qui existe déjà).
  - De la Task 3 : `cursorKm` et `onhover` d'`ElevationProfile`.
- Produit, deux nouvelles props facultatives de `RouteMap` :
  - `cursorM?: number | null`, une distance en mètres le long de la `geometry` choisie.
  - `onhover?: (m: number | null) => void`
- Ce qui change dans `RouteMapStub.svelte` :
  - L'attribut `data-cursor` reçoit `cursorM == null ? "" : String(cursorM)`.
  - Un événement DOM `maphover` (`detail: number | null`) appelle `onhover`.

**Dans `RouteMap.svelte` :**
- **Marqueur :** une seconde couche, `cursorLayer` (un `layerGroup`), est créée dans `onMount` après `layers`. Un `$effect` séparé ne dépend que de `L`, `map`, `cursorM`, `proposals` et `selected`. Il vide cette couche, puis, si `cursorM != null` et qu'un tracé est choisi, il ajoute à `pointAt(chosen.geometry, cursorM)` un `circleMarker` de rayon 7, `color: "#ffffff"`, `weight: 3`, `fillColor: ROUTE_COLOR`, `fillOpacity: 1`, `interactive: false`. Si `pointAt` renvoie `null` (au-delà de la fin), il utilise le dernier point.
- **Survol :**
  - Dans `onMount`, on écoute `m.on("mousemove", …)` et `m.on("mouseout", …)`.
  - Le gestionnaire lit une variable non réactive, `hoverGeometry: [number, number][] | null`, que l'effet de redessin met à jour : la `geometry` choisie, ou `null`.
  - Il projette chaque point avec `m.latLngToContainerPoint`, puis appelle `nearestOnLine(points, [e.containerPoint.x, e.containerPoint.y])`.
  - Si `dist <= 15`, il émet `onhover(alongM(hoverGeometry, seg, t))`. Sinon, il émet `onhover(null)`, mais seulement si la dernière valeur émise n'était pas déjà `null`.
  - Sur `mouseout`, il émet `null` (avec la même déduplication).

**Dans `Parcours.svelte` :**
- On ajoute :
  - `let hoverKm = $state<number | null>(null)`.
  - `const geometryM = $derived(selected ? lengthM(selected.geometry) : 0)`.
  - `const profileTotalKm = $derived(selected?.profile.at(-1)?.km ?? 0)`.
- `hoverKm` repasse à `null` quand `selectedId` change : un `$effect` qui lit `selectedId`, ou la remise à zéro aux endroits où `selectedId` est affecté. Le choix est laissé à l'exécutant, mais le test ci-dessous doit passer.
- `<RouteMap … cursorM={hoverKm == null ? null : profileKmToM(hoverKm, profileTotalKm, geometryM)} onhover={(m) => (hoverKm = m == null ? null : mToProfileKm(m, geometryM, profileTotalKm))} />`
- `<ElevationProfile … cursorKm={hoverKm} onhover={(km) => (hoverKm = km)} />`

- [ ] **Étape 1 : écrire les tests qui échouent** dans `Parcours.test.ts`. Ils réutilisent la mise en place existante pour arriver à l'état « résultats » avec `done([prop("p1"), prop("p2")])` et la proposition p1 choisie. Imiter le test existant le plus proche qui affiche le détail d'une proposition.

```ts
// le profil fait 12,2 km et le tracé de test mesure 2 × distanceM([48.84, 2.43], [48.85, 2.44])
test("survoler le profil place le point sur la carte, en proportion du tracé", async () => {
  /* … arrivée aux résultats, p1 choisie … */
  await fireEvent(screen.getByRole("img", { name: /Profil d'altitude/ }), new CustomEvent("echartaxis", { detail: 6.1 }));
  const half = distanceM([48.84, 2.43], [48.85, 2.44]);
  expect(Number(screen.getByTestId("route-map").dataset.cursor)).toBeCloseTo(half, 3);
});
test("survoler le tracé sur la carte pilote le profil", async () => {
  /* … */
  const half = distanceM([48.84, 2.43], [48.85, 2.44]);
  await fireEvent(screen.getByTestId("route-map"), new CustomEvent("maphover", { detail: half }));
  // 6,1 km → point de profil le plus proche : { km: 6 }, indice 1
  expect(screen.getByRole("img", { name: /Profil d'altitude/ }).dataset.pointer).toBe(JSON.stringify({ seriesIndex: 0, dataIndex: 1 }));
});
test("changer de proposition efface le curseur", async () => {
  /* … */
  await fireEvent(screen.getByRole("img", { name: /Profil d'altitude/ }), new CustomEvent("echartaxis", { detail: 6.1 }));
  await fireEvent.click(screen.getByRole("button", { name: "Proposition suivante" }));
  expect(screen.getByTestId("route-map").dataset.cursor).toBe("");
});
```

- [ ] **Étape 2 : lancer les tests et vérifier qu'ils échouent**

Commande : `npx vitest run src/routes/Parcours.test.ts`
Résultat attendu : FAIL.

- [ ] **Étape 3 : implémenter le branchement** dans `RouteMap.svelte`, `Parcours.svelte` et `RouteMapStub.svelte`, comme décrit ci-dessus.

- [ ] **Étape 4 : relancer tous les tests et le build, et vérifier qu'ils passent**

Commandes : `npm test`, puis `npm run build`
Résultat attendu : tous les tests passent et le build se termine sans erreur.

- [ ] **Étape 5 : vérifier dans le navigateur**

Lancer le front (`npm run dev`) et l'API, générer une boucle, puis contrôler :
1. Survoler le profil : le point orange à liseré blanc suit le tracé sur la carte, et la carte ne bouge pas.
2. Survoler le tracé : le curseur et l'infobulle (km, altitude) du profil suivent la souris. À plus de 15 px du tracé, tout disparaît.
3. Un clic juste à côté du tracé déplace toujours le départ.
4. Changer de proposition efface le point.
5. Sur la page Course, le profil ne change pas.

- [ ] **Étape 6 : commiter**

```bash
git add web/src/components/parcours/RouteMap.svelte web/src/routes/Parcours.svelte web/src/test/RouteMapStub.svelte web/src/routes/Parcours.test.ts
git commit -m "feat(parcours): curseur partagé entre la carte et le profil d'altitude"
```
