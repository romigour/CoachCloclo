# « Sans voiture » sans les trottoirs — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Les tronçons piétons/cyclables qui longent une route ouverte aux voitures ne sont plus classés `car_free` : ils prennent la classe de la route longée.

**Architecture:** Deux passes. (1) `osm.classify` reconnaît les trottoirs et passages taggés et les classe `small_road`. (2) Un nouvel index spatial de segments routiers (`coach/parcours/roadside.py`) mesure, pour chaque arête candidate, la proximité de ses points rééchantillonnés (tous les 20 m) aux routes ; `build_graph` reclasse l'arête en conséquence, au même endroit que le calcul de la part en forêt.

**Tech Stack:** Python 3, numpy, pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-sans-voiture-trottoirs-design.md`

## Global Constraints

- Rayon de proximité : `ROADSIDE_RADIUS_M = 15.0` ; part minimale : `ROADSIDE_MIN_SHARE = 0.6`. Constantes nommées en tête de `roadside.py`.
- Seules les classes `small_road`, `road`, `major_road` comptent comme « route » (pas `quasi_car_free`, pas `steps`).
- Ordre des classes routières : `small_road` < `road` < `major_road`.
- Formule de la part Sans voiture inchangée (`trace.py`, `car_free` + `steps`).
- Aucun changement d'interface web ni de format de cache.
- Construction du graphe en ville : pas plus de ~15 % plus lente.
- Commentaires et messages en français, comme le reste du module.

## Review Focus

1. Chemin perpendiculaire qui part d'une route (ne la touche qu'à une extrémité) → reste `car_free`.
2. Long chemin qui traverse une route en son milieu → reste `car_free`.
3. Trottoir de rue résidentielle qui débouche sur un boulevard → `small_road`, pas `major_road` (classe majoritaire, pas maximale).
4. Trottoir taggé `motor_vehicle=no` → jamais `car_free`.
5. Chemin le long d'une voie `service` ou `living_street` → reste `car_free` (ces voies ne sont pas des « routes » ici).

Chaque point a son test dans la tâche qui possède le code (tâche 1 pour le 4, tâche 2 pour 1-3 et 5 au niveau de l'index/de la décision, tâche 3 pour 1, 3 et 5 de bout en bout).

---

### Task 1: Trottoirs taggés dans `classify`

**Files:**
- Modify: `coach/parcours/osm.py` (`classify`, nouvelles constantes près de `_CAR_FREE`)
- Test: `tests/parcours/test_osm.py`

**Interfaces:**
- Produces: `is_roadside_tagged(tags: dict[str, str]) -> bool` dans `coach/parcours/osm.py` ; `ROADSIDE_CANDIDATES: frozenset[str] = frozenset({"footway", "path", "cycleway"})`.

- [ ] **Step 1: Write the failing tests**

Ajouter au paramétrage de `test_classify` :

```python
({"highway": "footway", "footway": "sidewalk"}, "small_road"),
({"highway": "footway", "footway": "crossing"}, "small_road"),
({"highway": "path", "footway": "sidewalk"}, "small_road"),
({"highway": "cycleway", "cycleway": "sidewalk"}, "small_road"),
({"highway": "cycleway", "cycleway": "crossing"}, "small_road"),
({"highway": "footway", "footway": "sidewalk", "motor_vehicle": "no"}, "small_road"),
({"highway": "footway", "footway": "sidewalk", "foot": "no"}, None),
({"highway": "footway", "footway": "access_aisle"}, "car_free"),
({"highway": "residential", "footway": "sidewalk"}, "small_road"),  # tag ignoré hors candidats
```

Et un test direct :

```python
def test_is_roadside_tagged():
    assert is_roadside_tagged({"highway": "footway", "footway": "sidewalk"})
    assert is_roadside_tagged({"highway": "path", "path": "crossing"})
    assert not is_roadside_tagged({"highway": "footway"})
    assert not is_roadside_tagged({"highway": "residential", "footway": "sidewalk"})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/parcours/test_osm.py -v`
Expected: FAIL (`is_roadside_tagged` introuvable ; cas sidewalk → `car_free`).

- [ ] **Step 3: Implement**

`is_roadside_tagged` : vrai si `highway ∈ ROADSIDE_CANDIDATES` et l'une des valeurs `tags["footway"]`, `tags["cycleway"]`, `tags["path"]` vaut `sidewalk` ou `crossing`. Dans `classify`, le test vient juste après le contrôle `connu` et **avant** la règle « accès motorisé interdit » ; il renvoie `"small_road"`. Les exclusions (`foot=no`, accès fermé sans `foot` autorisé) restent prioritaires.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/parcours/test_osm.py -v`
Expected: PASS (y compris `test_profiles_never_favour_roads`).

- [ ] **Step 5: Commit**

```bash
git add coach/parcours/osm.py tests/parcours/test_osm.py
git commit -m "feat(parcours): les trottoirs taggés ne sont plus sans voiture"
```

---

### Task 2: Index des routes et décision de reclassement

**Files:**
- Create: `coach/parcours/roadside.py`
- Test: `tests/parcours/test_roadside.py`

**Interfaces:**
- Consumes: `CostClass` de `coach.parcours.osm`.
- Produces :
  - `ROADSIDE_RADIUS_M: float = 15.0`, `ROADSIDE_MIN_SHARE: float = 0.6`
  - `ROAD_LEVEL: dict[CostClass, int] = {"small_road": 1, "road": 2, "major_road": 3}` ; `LEVEL_CLASS` inverse.
  - `class RoadIndex: __init__(self, roads: list[tuple[list[tuple[float, float]], CostClass]], radius_m: float = ROADSIDE_RADIUS_M)` — `roads` : (coords (lat, lon) d'un way, sa classe) ; seules les classes de `ROAD_LEVEL` sont indexées, les autres ignorées.
  - `RoadIndex.levels_near(self, lats: np.ndarray, lons: np.ndarray) -> np.ndarray` (int8, même longueur) : pour chaque point, le plus haut niveau de route dont un segment est à ≤ `radius_m`, 0 sinon.
  - `roadside_class(levels: np.ndarray, tagged: bool) -> CostClass | None` : décision pour une arête à partir des niveaux de ses points. Non taggée : `None` (inchangée) si la part de points de niveau > 0 est < `ROADSIDE_MIN_SHARE` ; sinon la classe du niveau **majoritaire** parmi les points > 0, à égalité la plus haute. Taggée : toujours une classe — le niveau majoritaire s'il existe au moins un point > 0, sinon `"small_road"`.

- [ ] **Step 1: Write the failing tests**

Avec `pt` de `tests.parcours.factories` (mètres → lat/lon) :

```python
def test_levels_near_parallel_and_far():
    idx = RoadIndex([([pt(0, 0), pt(1000, 0)], "major_road")])
    lats, lons = zip(*[pt(100, 8), pt(100, 14.9), pt(100, 16), pt(-20, 0)])
    assert idx.levels_near(np.array(lats), np.array(lons)).tolist() == [3, 3, 0, 0]

def test_levels_near_takes_highest_level():
    idx = RoadIndex([([pt(0, 0), pt(100, 0)], "small_road"), ([pt(0, 10), pt(100, 10)], "road")])
    lat, lon = pt(50, 5)
    assert idx.levels_near(np.array([lat]), np.array([lon])).tolist() == [2]

def test_levels_near_ignores_non_road_classes():
    idx = RoadIndex([([pt(0, 0), pt(100, 0)], "quasi_car_free"), ([pt(0, 0), pt(100, 0)], "car_free")])
    lat, lon = pt(50, 3)
    assert idx.levels_near(np.array([lat]), np.array([lon])).tolist() == [0]

def test_levels_near_long_segment_spanning_many_cells():
    idx = RoadIndex([([pt(0, 0), pt(5000, 0)], "road")])  # un seul segment de 5 km
    lat, lon = pt(2500, 10)
    assert idx.levels_near(np.array([lat]), np.array([lon])).tolist() == [2]

def test_roadside_class_untagged():
    assert roadside_class(np.array([0, 1, 1, 1, 1]), tagged=False) == "small_road"   # 80 %
    assert roadside_class(np.array([0, 0, 1, 1, 0]), tagged=False) is None            # 40 %
    assert roadside_class(np.array([0, 0, 0, 0, 3]), tagged=False) is None            # extrémité seule
    assert roadside_class(np.array([1, 1, 1, 1, 3]), tagged=False) == "small_road"   # débouche sur un boulevard
    assert roadside_class(np.array([2, 2, 3, 3, 0]), tagged=False) == "major_road"   # égalité → plus haute

def test_roadside_class_tagged():
    assert roadside_class(np.array([0, 0]), tagged=True) == "small_road"
    assert roadside_class(np.array([0, 3, 3]), tagged=True) == "major_road"

def test_empty_index():
    assert RoadIndex([]).levels_near(np.array([45.0]), np.array([5.0])).tolist() == [0]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/parcours/test_roadside.py -v`
Expected: FAIL (module introuvable).

- [ ] **Step 3: Implement `coach/parcours/roadside.py`**

Projection : une `LocalProjection` centrée sur le premier point indexé, appliquée en numpy (mêmes coefficients `_kx`, `_ky` ; ajouter à `LocalProjection` une méthode `to_xy_np(lats, lons) -> tuple[np.ndarray, np.ndarray]` si utile). Grille de cellules de côté `2 * radius_m` en mètres : chaque segment est inscrit dans toutes les cellules que touche sa boîte englobante élargie de `radius_m` (un segment de 5 km couvre donc ~170 cellules, c'est voulu). Requête : pour chaque point, seuls les segments de sa cellule sont testés (distance point-segment projetée, vectorisée par cellule ou par paquet). Ne pas boucler en Python sur tous les segments × points.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/parcours/test_roadside.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add coach/parcours/roadside.py coach/parcours/geo.py tests/parcours/test_roadside.py
git commit -m "feat(parcours): index des routes proches pour repérer les trottoirs"
```

---

### Task 3: Reclassement dans `build_graph`

**Files:**
- Modify: `coach/parcours/graph.py` (`build_graph`, après le calcul `forest`, avant la boucle `add_edge`)
- Test: `tests/parcours/test_graph.py`

**Interfaces:**
- Consumes: `RoadIndex`, `roadside_class` (tâche 2) ; `is_roadside_tagged`, `ROADSIDE_CANDIDATES` (tâche 1).
- Produces: les `Edge.cls` reclassées ; aucune signature publique ne change.

Règle : l'index est construit sur les ways retenus (`kept`) de classe routière, avec leurs coords d'origine. Est candidate une arête dont le way a `highway ∈ ROADSIDE_CANDIDATES` et dont la classe est `car_free` **ou** qui est `is_roadside_tagged`. Les niveaux sont calculés en un seul appel `levels_near(plat[mask], plon[mask])` sur les points des arêtes candidates, puis `roadside_class(niveaux_de_l_arête, tagged)` ; `None` garde la classe d'origine. Pas d'index ni de calcul s'il n'y a aucune candidate ou aucune route.

- [ ] **Step 1: Write the failing tests**

Avec `way`, `FlatGrid`, `OsmData` des factories (`way` sans tags = `highway=path`) :

```python
PRIMARY = {"highway": "primary"}
RESID = {"highway": "residential"}

def _cls_by_way(g):
    return {e.way_id: e.cls for e in g.edges}

def test_path_along_road_takes_road_class():
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY),
                   way(2, [3, 4], [(0, 8), (400, 8)])], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "major_road"

def test_path_40m_from_road_stays_car_free():
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY),
                   way(2, [3, 4], [(0, 40), (400, 40)])], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "car_free"

def test_path_leaving_road_stays_car_free():
    osm = OsmData([way(1, [1, 2, 3], [(0, 0), (200, 0), (400, 0)], PRIMARY),
                   way(2, [2, 4], [(200, 0), (200, 300)])], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "car_free"

def test_long_path_crossing_road_stays_car_free():
    osm = OsmData([way(1, [1, 2], [(-500, 0), (500, 0)], PRIMARY),
                   way(2, [3, 4], [(0, -300), (0, 300)])], [])  # pas de nœud partagé
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "car_free"

def test_sidewalk_ending_on_boulevard_is_small_road():
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)], RESID),
                   way(3, [5, 6], [(400, -200), (400, 200)], PRIMARY),
                   way(2, [3, 4], [(0, 8), (392, 8)])], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "small_road"

def test_path_along_service_road_stays_car_free():
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)], {"highway": "service"}),
                   way(2, [3, 4], [(0, 8), (400, 8)])], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "car_free"

def test_tagged_sidewalk_without_road_is_small_road():
    osm = OsmData([way(2, [3, 4], [(0, 8), (400, 8)], {"highway": "footway", "footway": "sidewalk"})], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "small_road"

def test_tagged_sidewalk_along_primary_is_major_road():
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY),
                   way(2, [3, 4], [(0, 8), (400, 8)], {"highway": "footway", "footway": "sidewalk"})], [])
    assert _cls_by_way(build_graph(osm, FlatGrid(0)))[2] == "major_road"

def test_path_along_road_only_reclassified_where_it_runs_alongside():
    # Longe la route sur 400 m, puis s'en écarte dans un parc : coupé au nœud 9 partagé avec un autre chemin.
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)], PRIMARY),
                   way(2, [3, 9, 4], [(0, 8), (400, 8), (400, 400)]),
                   way(5, [9, 6], [(400, 8), (600, 8)])], [])
    cls = {(e.way_id, round(e.length_m)): e.cls for e in build_graph(osm, FlatGrid(0)).edges}
    assert cls[(2, 400)] == "major_road" and cls[(2, 392)] == "car_free"
```

Étendre `test_build_performance_grid` : les ways horizontaux de la grille deviennent `{"highway": "residential"}` (aujourd'hui tous `path` par défaut), et on ajoute un `path` parallèle à chaque way horizontal, décalé de 8 m vers le nord, avec ses propres nœuds (aucun partagé, donc une arête par chemin). Vérifier en fin de test que ces chemins sont reclassés `small_road` ; adapter le compte d'arêtes (`2 * n * (n - 1) + n`) ; la borne de temps existante reste.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/parcours/test_graph.py -v`
Expected: les nouveaux tests de reclassement géométrique FAIL ; `test_tagged_sidewalk_without_road_is_small_road` passe déjà grâce à la tâche 1.

- [ ] **Step 3: Implement the reclassification in `build_graph`**

Selon la règle ci-dessus. La docstring de `build_graph` mentionne le reclassement des chemins en bord de route.

- [ ] **Step 4: Run the whole parcours suite**

Run: `pytest tests/parcours tests/services/test_parcours.py -v`
Expected: PASS. Si un test existant de `test_search.py` / `test_trace.py` casse parce qu'une fabrique place un `path` à moins de 15 m d'une route, décaler la géométrie de la fabrique plutôt que d'assouplir la règle, et le signaler dans le compte rendu.

- [ ] **Step 5: Mesure de performance**

Mesurer `build_graph` avant (commit de la tâche 2, extrait dans un `git worktree` temporaire) et après, sur la plus grosse zone urbaine du cache disque si elle existe (`ZoneStore` sur Nancy, la zone du guide), sinon sur la grille de `test_build_performance_grid` élargie à 81 × 81. Noter les deux temps dans le message de commit. Au-delà de +15 %, optimiser `levels_near` avant de committer.

- [ ] **Step 6: Commit**

```bash
git add coach/parcours/graph.py tests/parcours/test_graph.py
git commit -m "feat(parcours): les chemins qui longent une route prennent sa classe"
```

---

### Task 4: Vérification sur une vraie zone

**Files:** aucun (sauf ajustement des constantes de `roadside.py` si besoin).

- [ ] **Step 1:** Lancer l'application (skill `run` ou `README`), générer une boucle de ~10 km « Sans voiture » coché depuis le centre de Nancy (cas du guide) et le tracé urbain qui affichait 100 %.
- [ ] **Step 2:** Vérifier : la part Sans voiture du tracé urbain n'est plus à 100 % ; les propositions privilégient parcs, berges et chemins plutôt que les trottoirs ; aucune proposition n'échoue faute de candidat sur la zone de Nancy.
- [ ] **Step 3:** Si des trottoirs évidents restent `car_free` ou des chemins évidents sont déclassés, ajuster `ROADSIDE_RADIUS_M` / `ROADSIDE_MIN_SHARE` (et les tests qui en dépendent), relancer la suite, committer avec les valeurs retenues et la raison.
