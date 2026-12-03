# Raquettes urbaines : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** les boucles générées ne font plus de petits crochets hors forêt qui reviennent au même endroit (tour de parking, pâté de maisons).

**Architecture :** deux changements dans le générateur. (1) Un drapeau `no_waypoint` sur les arêtes `service=parking_aisle|driveway` empêche `_nearest_node` d'y accrocher un point de passage. (2) Une fonction pure `cut_lollipops` dans `search.py` retire les raquettes courtes hors forêt et les allers-retours qu'elles laissent. Elle est appelée à la fin de `_LoopSearch._build`, avant le calcul de longueur, si bien que `_fit_radius` compense la distance.

**Tech Stack :** Python, pytest (`uv run pytest`).

**Spec :** `docs/superpowers/specs/2026-12-03-raquettes-urbaines-design.md`

## Global Constraints

- Raquette coupée : longueur **≤ 800 m** (`LOLLIPOP_MAX_M = 800.0`) **et** part en forêt pondérée par la longueur **< 50 %** (`LOLLIPOP_FOREST_MAX = 0.5`).
- On ne coupe jamais la boucle entière (le retour final au départ), et jamais si le chemin restant serait vide.
- Points de passage interdits sur `highway=service` + `service=parking_aisle|driveway`. Ces voies restent dans le graphe et A\* peut toujours les emprunter.
- Les itinéraires A→B ne changent pas.
- Commentaires et docstrings en français, comme le reste du module.

## Review Focus

- **Départ dans une poche (parking, cour)** : le départ lui-même n'est pas un nœud repris au milieu. La boucle partie de là doit rester entière et non vide. Testé par `test_cut_lollipops_keeps_stem_only_path`.
- **Raquettes imbriquées ou en chaîne** (poche dans une poche, ou deux poches sur le même trajet) : toutes les raquettes courtes urbaines disparaissent. C'est pour ça qu'il y a une boucle jusqu'à point fixe. Testé par `test_cut_lollipops_removes_two_pockets`.
- **Seules des allées de parking à moins de 300 m d'un point de passage visé** : `_nearest_node` rend `None` et `_waypoint` se rapproche du départ comme aujourd'hui, sans planter. Testé par `test_nearest_node_none_when_only_parking_aisle`.
- **Scission d'une allée de parking par `snap`** : les deux moitiés gardent `no_waypoint`. Testé par `test_snap_keeps_no_waypoint`.
- **Boucles courtes (2 à 3 km) sur grille** : la coupe ne doit ni faire échouer l'ajustement du rayon ni rendre le résultat non déterministe. Les tests existants de `tests/parcours/test_search.py` doivent rester verts sans modification.

---

### Task 1 : Points de passage hors parkings et voies d'accès privées

**Files :**
- Modify : `coach/parcours/osm.py` (nouvelle fonction à côté de `classify`)
- Modify : `coach/parcours/graph.py` (`Edge`, `build_graph` ~l. 398-412, `snap` ~l. 545-560)
- Modify : `coach/parcours/search.py` (`_nearest_node`)
- Test : `tests/parcours/test_osm.py`, `tests/parcours/test_graph.py`, `tests/parcours/test_search.py`

**Interfaces :**
- Produces : `osm.no_waypoint(tags: dict[str, str]) -> bool`. Champ `Edge.no_waypoint: bool = False`, placé après `oneway`.

- [ ] **Step 1 : Écrire les tests qui échouent**

Dans `tests/parcours/test_osm.py` :
```python
@pytest.mark.parametrize("tags, expected", [
    ({"highway": "service", "service": "parking_aisle"}, True),
    ({"highway": "service", "service": "driveway"}, True),
    ({"highway": "service"}, False),
    ({"highway": "service", "service": "alley"}, False),
    ({"highway": "path"}, False),
])
def test_no_waypoint(tags, expected):
    assert no_waypoint(tags) is expected
```

Dans `tests/parcours/test_graph.py` :
- `test_edge_no_waypoint_from_tags` : `build_graph(straight_osm(400, {"highway": "service", "service": "parking_aisle"}), FlatGrid(0)).edges[0].no_waypoint is True`, et `False` avec `straight_osm(400)`.
- `test_snap_keeps_no_waypoint` : on scinde l'arête de parking de `straight_osm(400, …)` au milieu avec `snap(g, pt(200, 10))`, et les deux moitiés ont `no_waypoint is True`.

Dans `tests/parcours/test_search.py`, construire une petite carte : sentier `way(1, [1, 5, 2], [(0, 0), (500, 0), (1000, 0)])` + allée `way(2, [5, 6], [(500, 0), (500, 200)], {"highway": "service", "service": "parking_aisle"})`, avec `FlatGrid(200)`. Importer `way` et `pt` depuis `tests.parcours.factories`, et `_nearest_node`, `_reachable` depuis `search`.
```python
def test_nearest_node_skips_parking_aisle():
    g = build_graph(OsmData([path_way, aisle_way], []), FlatGrid(200))
    assert search._nearest_node(g, search._reachable(g, 1), pt(500, 200)) == 5

def test_nearest_node_none_when_only_parking_aisle():
    # Point à 400 m au nord : seule l'allée (bout à 200 m) est à moins de 300 m.
    g = build_graph(OsmData([path_way, aisle_way], []), FlatGrid(200))
    assert search._nearest_node(g, search._reachable(g, 1), pt(500, 450)) is None
```

- [ ] **Step 2 : Vérifier qu'ils échouent**

Run : `uv run pytest tests/parcours/test_osm.py tests/parcours/test_graph.py tests/parcours/test_search.py -k "no_waypoint or nearest_node" -v`
Expected : FAIL (`no_waypoint` introuvable, champ absent, nœud 6 rendu au lieu de 5).

- [ ] **Step 3 : Implémenter**

- `no_waypoint(tags)` : `tags.get("highway") == "service" and tags.get("service") in ("parking_aisle", "driveway")`.
- `Edge.no_waypoint: bool = False`. Dans `build_graph`, passer `no_waypoint=no_waypoint(w.tags)`. Dans `snap`, recopier `no_waypoint=e.no_waypoint`.
- `_nearest_node` : `continue` sur toute arête `e.no_waypoint`, avant le calcul de distance. Compléter la docstring : « … hors allées de parking et voies d'accès privées ».

- [ ] **Step 4 : Vérifier que tout passe**

Run : `uv run pytest tests/parcours -v`
Expected : PASS, y compris la comparaison avec `_reference_build` dans `test_graph.py`, qui ne compare pas le nouveau champ.

- [ ] **Step 5 : Commit**

```bash
git add coach/parcours/osm.py coach/parcours/graph.py coach/parcours/search.py tests/parcours
git commit -m "feat(parcours): pas de point de passage sur une allée de parking"
```

---

### Task 2 : Coupe des raquettes courtes hors forêt

**Files :**
- Modify : `coach/parcours/search.py` (constantes « boucles », nouvelle fonction `cut_lollipops`, `_LoopSearch._build`)
- Test : `tests/parcours/test_search.py`

**Interfaces :**
- Consumes : `Graph`, `Step = tuple[int, bool]` (id d'arête, sens u→v).
- Produces : `cut_lollipops(graph: Graph, path: list[Step], start: int) -> list[Step]`. Elle rend un chemin qui part de `start` sans raquette courte hors forêt, ou `path` tel quel si couper le viderait.

- [ ] **Step 1 : Écrire les tests qui échouent**

Carte commune : `rect_osm(1000, 1000, extra=[...])` (boucle de 4 km, nœuds 1→2→3→4). On y ajoute une tige `way(10, [2, 20], [(1000, 0), (1100, 0)])` et une poche carrée de côté `c` : `20→21 (1100+c, 0)`, `21→22 (1100+c, c)`, `22→23 (1100, c)`, `23→20`, chacune un way à 2 nœuds. Helper de test `step(g, a, b) -> Step` : l'arête qui relie `a` et `b`, avec le sens. Helper `walk(g, nodes) -> list[Step]`.

```python
OUTER = [1, 2, 3, 4, 1]
POCKET = [1, 2, 20, 21, 22, 23, 20, 2, 3, 4, 1]

def test_cut_lollipops_removes_pocket_and_stem():       # c = 100 : poche 400 m, tige 100 m
    g = pocket_graph(100)
    assert cut_lollipops(g, walk(g, POCKET), 1) == walk(g, OUTER)

def test_cut_lollipops_keeps_forest_pocket():            # forest_share = 1.0 sur les 4 arêtes de la poche
    ...
    assert cut_lollipops(g, path, 1) == path

def test_cut_lollipops_keeps_long_pocket():              # c = 250 : poche 1000 m > 800 m
    ...
    assert cut_lollipops(g, path, 1) == path

def test_cut_lollipops_keeps_whole_short_loop():         # rect_osm(150, 150) : boucle de 600 m
    g = build_graph(rect_osm(150, 150), FlatGrid(200))
    path = walk(g, [1, 2, 3, 4, 1])
    assert cut_lollipops(g, path, 1) == path

def test_cut_lollipops_keeps_stem_only_path():           # départ 2 : 2→20, poche, 20→2 ; couper viderait tout
    g = pocket_graph(100)
    path = walk(g, [2, 20, 21, 22, 23, 20, 2])
    assert cut_lollipops(g, path, 2) == path

def test_cut_lollipops_removes_two_pockets():            # 2e poche identique accrochée au nœud 3 (nœuds 30-33)
    ...
    assert cut_lollipops(g, path, 1) == walk(g, OUTER)
```

- [ ] **Step 2 : Vérifier qu'ils échouent**

Run : `uv run pytest tests/parcours/test_search.py -k cut_lollipops -v`
Expected : FAIL (`cut_lollipops` introuvable).

- [ ] **Step 3 : Implémenter `cut_lollipops` dans `coach/parcours/search.py`**

Constantes dans le bloc « boucles » : `LOLLIPOP_MAX_M = 800.0`, `LOLLIPOP_FOREST_MAX = 0.5`. Extraire l'annulation des allers-retours de `_build` dans `_cancel_backtracks(path: list[Step]) -> list[Step]` (même pile qu'aujourd'hui). Algorithme :

```python
def cut_lollipops(graph, path, start):
    """Retire les raquettes courtes hors forêt (spec 2026-12-03), puis les allers-retours."""
    out = _cancel_backtracks(path)
    while True:
        nodes = [start] + [graph.edges[e].v if f else graph.edges[e].u for e, f in out]
        seen: dict[int, int] = {}
        cut = None
        for i, n in enumerate(nodes):
            j = seen.get(n)
            if j is not None and not (j == 0 and i == len(nodes) - 1):
                seg = out[j:i]
                length = _length(graph, seg)
                forest = sum(graph.edges[e].length_m * graph.edges[e].forest_share for e, _ in seg)
                if length <= LOLLIPOP_MAX_M and forest < LOLLIPOP_FOREST_MAX * length:
                    cut = (j, i)
                    break
            seen[n] = i   # dernier passage : on détecte la plus petite raquette
        if cut is None:
            return out
        shorter = _cancel_backtracks(out[: cut[0]] + out[cut[1] :])
        if not shorter:
            return out if out else path
        out = shorter
```

Une raquette déjà examinée mais conservée (en forêt, ou trop longue) ne doit pas bloquer la recherche des suivantes. Comme `seen[n]` est mis à jour sur chaque passage, la boucle `for` continue au-delà d'elle.

- [ ] **Step 4 : Brancher dans `_LoopSearch._build`**

Remplacer la pile locale par l'accumulation brute des étapes (la pénalité `used` reste inchangée), puis `path = cut_lollipops(self.g, steps, self.start)` et `return path or None`. Garder la mention « Aller-retour vers un point de passage » dans la docstring de `_cancel_backtracks`.

- [ ] **Step 5 : Vérifier que tout passe**

Run : `uv run pytest tests/parcours tests/services/test_parcours.py tests/api/test_parcours_api.py -v`
Expected : PASS, et tous les tests de boucle existants verts sans modification.

- [ ] **Step 6 : Commit**

```bash
git add coach/parcours/search.py tests/parcours/test_search.py
git commit -m "feat(parcours): coupe des petites raquettes hors forêt dans les boucles"
```
