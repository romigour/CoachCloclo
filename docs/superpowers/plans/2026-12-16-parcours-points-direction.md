# Points de passage et direction — plan d'implémentation (livraison 2 sur 4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** L'athlète pose sur la carte de 1 à 10 points par lesquels toutes les propositions passent, ou choisit un côté vers lequel partir.

**Architecture:** Les points imposés deviennent des points du réseau de liaisons (`network.py`), et l'enchaînement (`chain.py`) n'accepte une boucle que s'ils sont tous vus. Un nouveau module `tours.py` calcule le tour le plus court par les points (distance minimale annoncée) et sert de secours quand l'enchaînement ne trouve pas assez. La direction filtre les points du réseau. Côté front, un menu au clic sur la carte, une liste « Passer par » et une rose des vents.

**Tech Stack:** Python 3 (sans nouvelle dépendance), numpy, pytest ; Svelte 5, Leaflet, vitest.

**Spec:** `docs/superpowers/specs/2026-12-15-parcours-relief-cotes-design.md`, sections 5.4, 5.6 à 5.8, 6.1, 6.2, 7 et 9. Les onglets, « Côtes autour d'ici » et les côtes imposées appartiennent aux livraisons 3 et 4.

## Global Constraints

- Une demande sans point ni direction donne exactement les mêmes résultats qu'en 1.12.0, à graine égale.
- 1 à 10 points ; accroche à 300 m au plus ; ordre de passage choisi par l'application.
- Aller-retour admis à un point imposé : 300 m au plus dans chaque sens, plus les tronçons sans autre accès, quelle que soit leur longueur. Il compte dans « Repris » mais ne fait pas rejeter. Partout ailleurs, reprise ≤ 10 %.
- Direction : boucle seulement ; au-delà de 6 % de la distance autour du départ, ±60°. Les points imposés y échappent.
- Avec des points imposés, pas de recherche d'objectif ; les points d'intérêt sur le chemin restent indiqués.
- Recherche, distance minimale comprise : 10 s visées, jamais plus de 12 s après la construction du graphe. L'annulation (`JobCancelled`) est consultée pendant tous les calculs longs.
- Textes exacts : « Aucun chemin praticable près du point 2 » ; « Le point 2 est trop loin : il faut plus de 24 km » ; « Il faut au moins 14 km pour passer par tes 3 points » ; « Passer à 14 km » ; « Ces points sont trop loin de ton départ pour une boucle » ; « Aucune boucle de 20 km avec 600 m de D+ vers l'est ; essaie une autre direction ou un D+ plus bas » ; « Tes points de passage remplacent les points d'intérêt ».
- Commentaires, docstrings et messages en français, constantes nommées en tête de module.
- Tests : `uv run pytest` ; front : `npm test` dans `web/`.

## Mesuré avant d'écrire ce plan (copie jetable du moteur, vraies cartes)

| Essai | Résultat |
|---|---|
| 1 à 3 points, 20 km / 400 m, trois départs | 5 conformes dans 13 cas sur 15, 3 et 2 dans les deux autres, 6 à 9 s |
| 5 points, 20 km / 400 m | 0 à 5 selon la marge laissée par les points |
| Direction, 12 essais (20 km / 400 m et 10 km plat) | 5 conformes à chaque fois, point le plus loin à 60° au plus |
| 42 et 60 km, 1 et 3 points | 2 à 5 conformes, 6 à 10 s |

Quatre enseignements que la conception n'avait pas, repris dans les tâches :

1. **À la distance minimale, l'enchaînement ne trouve presque rien** (boucle dans 4 cas sur 12). Un tour dosé entre « le plus court » et « le plus agréable » en trouve une dans 23 cas sur 24, en moins de 3 s (tâche 3).
2. **Arrondir au km supérieur peut tomber à côté** : 4,6 km annoncés « 5 km » ne donnaient rien. D'où la règle de `announced_km` (tâche 3).
3. **Un point desservi par un seul bon chemin bloque tout** : 0 boucle, puis 5 une fois un second accès ajouté au réseau (tâche 4).
4. **Dès 3 points, les boucles se ressemblent forcément** : admettre 70 % de longueur commune, comme en aller simple, au lieu de 50 %, fait passer de 2 à 5 et de 3 à 5 conformes (tâche 4).

## Review Focus

1. Point posé très près du départ, ou deux points au même endroit → la boucle se fait normalement, sans erreur ni message (tâche 2).
2. Point au bout d'une impasse de plus de 300 m → des boucles, avec l'aller-retour compté dans « Repris » (tâches 2 et 4).
3. Point sur une rive ou une île non reliée au départ → un message qui nomme le point, pas « erreur inattendue » (tâche 5).
4. Points posés, puis passage en aller simple et retour en boucle → les points restent, la direction n'est pas envoyée en aller simple (tâche 6).
5. Clic sur la carte pendant qu'un menu est déjà ouvert, ou pendant une génération → pas de départ déplacé par surprise (tâche 7).

## Fichiers

| Fichier | Rôle |
|---|---|
| `coach/parcours/via.py` (nouveau) | `Vias` : points imposés et tronçons sans autre accès |
| `coach/parcours/tours.py` (nouveau) | Ordres de passage, tour le plus court, boucles de secours, aller simple par des points |
| `coach/parcours/geo.py` | `Sector` : côté choisi |
| `coach/parcours/models.py`, `zone.py` | Nouveaux champs, emprise élargie, minimum à vol d'oiseau |
| `coach/parcours/trace.py`, `search.py` | Contrôle des aller-retours admis ; plusieurs nœuds protégés du nettoyage |
| `coach/parcours/network.py`, `chain.py`, `relief.py` | Points imposés et direction dans la recherche |
| `coach/services/parcours.py` | Accroche, messages, distance minimale |
| `web/src/lib/{api,parcours}.ts` | Types, résumé, emprise, directions |
| `web/src/components/parcours/PlaceSearch.svelte` (extrait de `RouteForm`) | Recherche d'un lieu, pour le départ et pour les points |
| `web/src/components/parcours/{ViaList,DirectionPicker,MapMenu}.svelte` (nouveaux) | « Passer par », rose des vents, menu au clic |
| `web/src/components/parcours/{RouteForm,RouteMap}.svelte`, `web/src/routes/Parcours.svelte` | Branchement |

---

### Task 1: Demande, côté choisi et zone chargée

**Files:**
- Modify: `coach/parcours/models.py`, `coach/parcours/geo.py`, `coach/parcours/zone.py`
- Test: `tests/parcours/test_models.py`, `test_geo.py`, `test_zone.py`

**Interfaces:**
- Produces :

```python
# models.py
VIA_MAX = 10
Direction = Literal["n", "ne", "e", "se", "s", "so", "o", "no"]
class RouteRequest: via: list[LatLon] = []          # 10 au plus
                    direction: Direction | None = None   # boucle seulement
class RouteResult:  min_distance_km: float | None = None
def crow_tour_km(start: LatLon, via: list[LatLon], end: LatLon | None) -> float   # plus court tour à vol d'oiseau, exact
# geo.py
BEARINGS: dict[str, float]          # n=0, ne=45, e=90 … no=315
SECTOR_HALF_DEG = 60.0; SECTOR_FREE_SHARE = 0.06
@dataclass(frozen=True)
class Sector:
    bearing_deg: float
    free_m: float                   # rayon libre autour du départ
    def holds(self, x: float, y: float) -> bool      # mètres à l'est et au nord du départ
def sector_of(direction: str | None, distance_km: float) -> Sector | None
```

- [ ] **Step 1: Écrire les tests**

```python
def test_at_most_ten_vias():            # 11 points → ValidationError ; 10 acceptés
def test_direction_is_refused_in_a_to_b():   # ValidationError « Une direction ne vaut que pour une boucle. »
def test_a_to_b_with_vias_counts_the_detour():
    # départ et arrivée à 5 km, un point à 25 km : 1,5 × tour à vol d'oiseau > 60 → même message « Le trajet est trop long… »
def test_crow_tour_takes_the_best_order():
    # points sur une ligne à 3, 1 et 2 km : 6 km, quel que soit l'ordre de saisie
def test_sector_holds():
    s = Sector(90, 1000)
    assert s.holds(5000, 0) and s.holds(2500, 4300) and not s.holds(2500, 4400)   # 60° environ
    assert s.holds(-900, 0) and not s.holds(-1100, 0)                              # rayon libre
def test_sector_across_north():          # Sector(0, 0) : (-100, 1000) et (100, 1000) acceptés
def test_bbox_unchanged_without_via_or_direction():   # mêmes valeurs qu'avant pour une boucle et un aller simple
def test_bbox_contains_vias_with_two_km_margin():
    # boucle de 6 km, point à 6 km à l'est : bord est à 8 km du départ, bord ouest inchangé (3 km)
def test_direction_extends_one_side():
    # 20 km, « e » : est à 8 km, ouest, nord et sud à 5 km ; « ne » : nord et est à 8·cos 45° = 5,66 km
def test_a_to_b_bbox_contains_vias():    # marge actuelle de l'aller simple autour des points
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_models.py tests/parcours/test_geo.py tests/parcours/test_zone.py -q` → FAIL.
- [ ] **Step 3: Implémenter.** `zone.py` : `VIA_MARGIN_KM = 2.0`, `DIRECTION_REACH = 0.4` ; prolongement = 0,4 × distance × composante du cap vers ce bord, jamais moins que l'emprise actuelle. `crow_tour_km` : programmation dynamique sur les sous-ensembles (1 024 états à 10 points).
- [ ] **Step 4: Vérifier** — même commande → PASS.
- [ ] **Step 5: Commit** — `feat(parcours): points de passage et direction dans la demande`.

---

### Task 2: Points imposés et contrôle des aller-retours

**Files:**
- Create: `coach/parcours/via.py`
- Modify: `coach/parcours/trace.py` (`check`), `coach/parcours/search.py` (`_cancel_backtracks`, `cut_lollipops`, `control`), `coach/parcours/chain.py` (appels)
- Test: `tests/parcours/test_via.py` (nouveau), `test_trace.py`, `test_search.py`

**Interfaces:**
- Produces :

```python
# via.py (ne dépend que de graph)
@dataclass(frozen=True)
class Vias:
    nodes: tuple[int, ...]      # distincts, ordre de saisie, sans le départ ni l'arrivée
    forced: frozenset[int]      # tronçons sans autre accès entre le départ et un des points
def find_vias(graph: Graph, start: int, nodes: Sequence[int], end: int | None = None) -> Vias | None
                                # None : aucun point utile (liste vide, ou tous sur le départ)
# trace.py
SPUR_MAX_M = 300.0              # déplacé depuis search.py, qui le réimporte
def check(graph, path, req, objective_node=None, reuse_max=REUSE_MAX_LOOP, vias: Vias | None = None) -> Check
# search.py : `keep` devient un ensemble de nœuds protégés
def _cancel_backtracks(graph, path, keep: Collection[int] = ()) -> list[Step]
def cut_lollipops(graph, path, start, keep: Collection[int] = ()) -> list[Step]
def control(graph, path, start, req, target, pois, reuse_max=REUSE_MAX_LOOP, vias=None) -> Check
def visits_all(graph, path, start, vias: Vias | None) -> bool     # True si vias est None
```

Les tests existants qui passent `keep=40` deviennent `keep={40}`.

Règles de `check` avec `vias` :
- un demi-tour par point imposé est admis si l'aller-retour contigu autour de ce nœud, **sans compter les tronçons de `forced`**, fait au plus `SPUR_MAX_M` dans chaque sens ;
- la longueur reprise de cet aller-retour, et toute reprise d'un tronçon de `forced`, sont retirées du calcul de rejet, pas de `reused_share` ;
- le tronc de départ (500 m admis) est compté hors `forced`, pour ne pas retirer deux fois la même longueur ;
- en aller simple avec `vias`, la reprise restante peut aller jusqu'à `REUSE_MAX_LOOP` au lieu de 0 (mesuré : sinon 9 à 40 m de reprise à un carrefour font tout rejeter).

- [ ] **Step 1: Écrire les tests** (`dead_end` et `big_grid` viennent de `tests/parcours/helpers.py`)

```python
def test_forced_edges_are_the_only_access():
    g, _ = dead_end(600)                       # nœud 99 au bout d'un sentier de 600 m
    v = find_vias(g, BIG_CENTER, [99])
    assert sum(g.edges[e].length_m for e in v.forced) == pytest.approx(600, rel=1e-2)
def test_no_forced_edge_inside_a_grid():       # nœud de grille → forced vide
def test_same_place_and_start_are_dropped():   # [départ, a, a] → nodes == (a,) ; [départ] → None
def test_long_dead_end_is_allowed_at_a_via():
    # tour de grille de 6 km + aller-retour de 600 m : rejeté sans vias, non rejeté avec,
    # et reused_share ≈ 600 / longueur totale dans les deux cas
def test_short_spur_is_allowed_at_a_via():     # aller-retour d'un tronçon de grille (200 m) : admis
def test_long_spur_with_another_access_is_rejected():   # deux tronçons de grille (400 m) : « Demi-tour sur le parcours »
def test_second_u_turn_at_the_same_via_is_rejected():
def test_reuse_elsewhere_still_counts():       # 15 % repris ailleurs qu'au point : rejeté
def test_a_to_b_with_vias_tolerates_small_reuse():      # 5 % repris : non rejeté avec vias, rejeté sans
def test_cut_lollipops_keeps_every_protected_node():    # deux nœuds protégés, deux aller-retours gardés
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_via.py tests/parcours/test_trace.py tests/parcours/test_search.py -q`.
- [ ] **Step 3: Implémenter.** `forced` : parcours en profondeur itératif depuis le départ (numéro d'ordre et plus petit numéro atteignable), puis, pour chaque point, les ponts rencontrés en remontant l'arbre. Mesuré : 0,1 à 0,4 s sur 60 000 nœuds. Les doubles sens uniques ne comptent pas (graphe pris sans orientation).
- [ ] **Step 4: Vérifier** — même commande, puis `uv run pytest tests/parcours -q` → PASS.
- [ ] **Step 5: Commit** — `feat(parcours): contrôle des aller-retours vers un point imposé`.

---

### Task 3: Tours par les points

**Files:**
- Create: `coach/parcours/tours.py`
- Test: `tests/parcours/test_tours.py`

**Interfaces:**
- Consumes: `Vias`, `check(vias=…)`, `cut_lollipops(keep=…)`, `visits_all`, `Sector`, `_astar`, `_params`.
- Produces :

```python
TOUR_ORDERS = 3
VIA_OVERLAP_MAX = 0.7; VIA_OVERLAP_FROM = 3     # longueur commune admise à partir de 3 points
def via_overlap_max(vias: Vias | None) -> float  # 0,5, ou 0,7 dès 3 points
def lengths_between(graph, nodes: Sequence[int], profile, cancelled) -> dict[tuple[int, int], float]
def best_orders(dist, start: int, nodes: Sequence[int], end: int, k: int = TOUR_ORDERS) -> list[tuple[int, ...]]
def shortest_tour(graph, start, req, vias, deadline, cancelled) -> Candidate | None   # non rejeté ; None : aucun
def announced_km(shortest_km: float) -> float
def tour_loops(graph, start, req, deadline, cancelled, rng, *, vias=None, sector=None, pois=(),
               kept: Sequence[Candidate] = (), want: int = LOOP_MIN_PROPOSALS) -> list[Candidate]
def via_routes(graph, start, end, req, deadline, cancelled, vias) -> list[Candidate]
```

- `best_orders` : programmation dynamique sur les sous-ensembles, en gardant les `k` meilleurs débuts par état (0,1 s à 10 points). En boucle, un ordre et son inverse ne comptent qu'une fois.
- Assemblage commun : A* d'arrêt en arrêt ; chaque tronçon déjà pris et absent de `forced` est pénalisé de `LOOP_REUSE_PENALTY` ; puis `cut_lollipops(keep=vias.nodes)`.
- `shortest_tour` : les 3 meilleurs ordres, tous les poids de classe à 1, sans préférence forêt ; rend le plus court non rejeté.
- `announced_km` : km supérieur si le tour le plus court tient à ±5 % de ce km, sinon dixième supérieur ; 3 km au moins.

`tour_loops` a deux étages, jusqu'à `want` boucles distinctes de `kept` et entre elles :

```text
Étage 1, dosage (seulement avec des points) — pour chacun des 3 meilleurs ordres :
    profil(t) = { classe : poids de la demande ** t }     # t=0 le plus court, t=1 le plus agréable
    essayer t=1 ; trop court d'au moins 5 % → ordre suivant (il faudra un point libre)
    essayer t=0 ; trop long → ordre suivant
    puis dichotomie sur t, 4 essais au plus ; garder la première boucle à ±4,8 % non rejetée
Étage 2, point libre — jusqu'à l'échéance :
    600 nœuds au plus tirés au sort, sans voiture si demandé, à moins de 0,45 × distance, dans le côté choisi
    estimation = tour − tronçon remplacé + facteur × (vol a→m + vol m→b)      # facteur 1,35 au départ
    tirer parmi les 15 meilleures estimations, assembler avec le profil de la demande, contrôler
    facteur += 0,3 × (détour constaté / vol − facteur), borné entre 1,0 et 2,5
```

Sans point imposé (direction sur une très grande zone), l'étage 2 part du tour vide « départ → départ ».

- [ ] **Step 1: Écrire les tests**

```python
def test_best_orders_are_exact():        # 6 points tirés au sort : mêmes 3 longueurs que l'énumération complète
def test_reverse_order_counts_once():
def test_shortest_tour_visits_every_point():   # 3 nœuds de big_grid saisis dans les 6 ordres : même longueur
def test_shortest_tour_comes_back_another_way():  # un seul point : reprise ≤ 10 %
@pytest.mark.parametrize("km,announced", [(13.64, 14), (4.6, 4.6), (4.61, 4.7), (17.86, 18), (12.0, 12), (2.1, 3)])
def test_announced_km(km, announced):
def test_loop_exists_at_the_announced_distance():
    # 1, 2 et 3 points sur hills() : tour_loops à announced_km(shortest_tour) rend au moins une boucle non rejetée
def test_free_point_fills_a_long_distance():   # 1 point à 600 m, 8 km demandés : 8 km ± 5 %, point visité
def test_sector_without_via():           # big_grid, vers l'est : nœud le plus loin de chaque boucle dans le secteur
def test_loops_differ():                 # longueur commune ≤ via_overlap_max(vias)
def test_via_routes_visits_all_in_the_best_order():
def test_deadline_and_cancel():          # échéance passée → [] ; cancelled → JobCancelled
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_tours.py -q`.
- [ ] **Step 3: Implémenter.** `via_routes` : comme `search_a_to_b` (3 variantes, 6 essais, tronçons déjà proposés pénalisés), d'arrêt en arrêt dans le meilleur ordre, distances pesées par le profil de la demande.
- [ ] **Step 4: Vérifier** → PASS.
- [ ] **Step 5: Commit** — `feat(parcours): tours par les points de passage`.

---

### Task 4: Points imposés et direction dans l'enchaînement

**Files:**
- Modify: `coach/parcours/network.py`, `coach/parcours/chain.py`
- Test: `tests/parcours/test_network.py`, `test_chain.py`

**Interfaces:**
- Produces :

```python
def build_network(graph, start, req, deadline, cancelled, rng, targets=(), *, vias: Vias | None = None,
                  sector: Sector | None = None) -> Network
class Network: vias: Vias | None = None
               sector: Sector | None = None
               to_via: dict[int, dict[int, float]]      # point imposé → {point : longueur du meilleur chemin vers lui}
```

`chain_loops` garde sa signature et lit `net.vias` et `net.sector`.

**Réseau**
- Les points imposés passent en premier dans `net.points`. Pour eux, retour au départ cherché jusqu'à 1,0 × distance, et liaisons de moins de 200 m gardées (sinon un point à 100 m du départ serait injoignable).
- Direction : seuls les nœuds que `sector.holds` accepte peuvent devenir des points ; les points imposés y échappent.
- Second accès : si au moins 80 % des liaisons qui partent d'un point imposé commencent par les mêmes tronçons, sur plus de 300 m hors `forced`, calculer un second arbre depuis ce point sur le graphe complet (pas la version contractée, qui a perdu les variantes), ces tronçons pesant 5 fois plus. Ajouter les liaisons qui les évitent, dans les deux sens, sauf à rebours d'un sens unique. Mesuré : 0 à 0,6 s.

**Enchaînement**
- Chaque liaison porte l'ensemble des points imposés vus **en chemin**, pas seulement à son bout, et chaque suite leur réunion (masque de bits).
- Une suite est abandonnée si sa longueur, plus le plus court chemin qui voit les points restants puis rentre, dépasse `LENGTH_MAX`. Table calculée une fois : sous-ensembles × points du réseau, à partir de `to_via`. Ce minorant couvre tous les ordres de passage, sans les énumérer.
- Une boucle ne se ferme que si tous les points sont vus, et `visits_all` est vérifié après nettoyage.
- Raccord à un point imposé : aller-retour gardé si sa part hors `forced` fait au plus 300 m, refusé sinon ; il ne compte pas dans la reprise de la suite.
- Longueur commune admise : `via_overlap_max(vias)` ; `SIMILAR_MAX` vaut cette valeur + 0,1.
- Direction : une boucle dont le nœud le plus éloigné du départ sort du secteur est écartée au contrôle.

- [ ] **Step 1: Écrire les tests**

```python
# réseau
def test_vias_are_points_with_short_legs():       # point à 100 m du départ : liaison départ → point
def test_sector_limits_points_but_not_vias():
def test_second_way_out_of_a_badly_served_via():
    # grille + point relié par un sentier de 500 m et par une rue de 900 m :
    # au moins une liaison part du point sans emprunter le sentier
def test_network_unchanged_without_vias():        # mêmes points et liaisons qu'avant, à graine égale
# enchaînement, sur hills()
def test_every_loop_visits_every_via():           # 1 puis 3 points, saisis dans deux ordres différents
def test_via_passed_in_the_middle_of_a_leg_counts():
def test_dead_end_via_gives_loops():              # dead_end(600) : boucles conformes, reprise affichée > 0
def test_farthest_node_is_in_the_sector():        # big_grid, quatre directions
def test_chain_unchanged_without_vias():          # mêmes boucles qu'avant, à graine égale
```

Les deux tests « unchanged » comparent à des valeurs relevées **avant** toute modification, au début de cette tâche : nombre de points et de liaisons, (distance, D+) des boucles de `hills()` pour les graines 1 et 2.

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_network.py tests/parcours/test_chain.py -q`.
- [ ] **Step 3: Implémenter**, puis vérifier → PASS.
- [ ] **Step 4: Commit** — `feat(parcours): enchaînement par des points imposés et vers une direction`.

---

### Task 5: Orchestration, service et messages

**Files:**
- Modify: `coach/parcours/relief.py`, `coach/services/parcours.py`
- Test: `tests/parcours/test_relief.py`, `tests/services/test_parcours.py`, `tests/api/test_parcours_api.py`

**Interfaces:**
- Produces : `find_loops(…, pois=None, stats=None, *, vias: Vias | None = None, sector: Sector | None = None)`. Le service ne passe `vias` et `sector` que s'ils existent, pour que les moteurs de l'évaluation gardent leur signature.

**Ordre des étapes avec un point ou une direction** (la recherche en cercle n'est jamais appelée) :
1. réseau jusqu'à 50 % du temps, enchaînement jusqu'à `TOUR_FROM = 8 / 12` ;
2. moins de 3 conformes : `tour_loops` jusqu'à `CIRCLE_UNTIL` ;
3. montées refaites (Cible et Max), puis au mieux, comme aujourd'hui.

Plus de `RELIEF_MAX_NODES` nœuds : `tour_loops` seul, jusqu'à l'échéance. Avec une direction, les objectifs hors du secteur sont écartés. Avec des points, aucun objectif, mais `pois` est toujours passé au contrôle.

**Service, dans l'ordre** :

| Moment | Condition | Réponse |
|---|---|---|
| Avant le chargement, boucle | 2 × vol d'un point > 1,05 × distance | erreur « Le point 2 est trop loin : il faut plus de 24 km » (le plus loin ; km inférieur du minimum) |
| Avant le chargement, boucle | `crow_tour_km` > 1,05 × distance | erreur « Tes points sont trop éloignés les uns des autres : il faut plus de 24 km » |
| Accroche | rien à 300 m | erreur « Aucun chemin praticable près du point 2 » |
| Composante du départ | point ailleurs | erreur « Le point 2 n'est pas relié au départ par des chemins praticables » |
| Avant la recherche, boucle | `shortest_tour` > 1,05 × distance | résultat sans proposition, message « Il faut au moins 14 km pour passer par tes 3 points », `min_distance_km=14.0` |
| Idem, minimum > 60 km | | message « Ces points sont trop loin de ton départ pour une boucle », `min_distance_km=None` |
| Aucune boucle, direction | Cible | « Aucune boucle de 20 km avec 600 m de D+ vers l'est ; essaie une autre direction ou un D+ plus bas » |
| Aucune boucle, direction | Plat ou Max | « Aucune boucle de 20 km vers l'est ; essaie une autre direction ou une autre distance » |
| Aucune boucle, points | | « Aucune boucle de 20 km par tes 3 points ; essaie une autre distance ou retire un point » |

Les numéros sont ceux de la saisie. Un seul point : « par ton point de passage ». Avec points et direction, le message des points l'emporte. L'échéance part avant `shortest_tour`. Les avis sur les points d'intérêt ne sont pas émis avec des points imposés. Aller simple avec points : `via_routes`.

- [ ] **Step 1: Écrire les tests** — un par ligne du tableau, plus :

```python
# relief, avec la doublure Steps existante étendue à tour_loops
def test_circle_is_never_used_with_vias_or_a_direction(monkeypatch):
def test_tours_complete_a_short_chain(monkeypatch):     # chaîne 1, tours 2 → pas de montée refaite
def test_very_large_zone_uses_tours(monkeypatch):
def test_tour_like_a_chained_loop_is_not_shown_twice(monkeypatch):
# service, sur SyntheticStore
def test_relaunch_at_the_announced_distance_gives_a_loop():   # même demande avec distance_km=min_distance_km
def test_poi_on_the_way_is_listed_with_vias():
def test_a_to_b_by_points():
def test_request_without_new_fields_is_still_valid():          # API : corps de la 1.12.0
def test_min_distance_in_the_job_state():                      # API : champ présent dans result
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_relief.py tests/services/test_parcours.py tests/api/test_parcours_api.py -q`.
- [ ] **Step 3: Implémenter**, vérifier, puis `uv run pytest -q` → tout vert.
- [ ] **Step 4: Commit** — `feat(parcours): boucles et trajets par des points, ou vers une direction`.

---

### Task 6: Formulaire

**Files:**
- Create: `web/src/components/parcours/PlaceSearch.svelte`, `ViaList.svelte`, `DirectionPicker.svelte`
- Modify: `web/src/lib/api.ts`, `web/src/lib/parcours.ts`, `web/src/components/parcours/RouteForm.svelte`, `web/src/routes/Parcours.svelte`
- Test: `web/src/lib/parcours.test.ts`, `web/src/routes/Parcours.test.ts`

**Interfaces:**
- Produces :

```ts
// api.ts
export type Direction = "n" | "ne" | "e" | "se" | "s" | "so" | "o" | "no";
RouteRequest: { via?: LatLon[]; direction?: Direction | null }
RouteResult:  { min_distance_km?: number | null }
// parcours.ts
export type ViaPoint = LatLon & { name: string | null };
export const VIA_MAX = 10;
export const DIRECTIONS: { key: Direction; label: string; toward: string; bearing: number }[];
                                     // { key: "e", label: "Est", toward: "vers l'est", bearing: 90 }
export function directionTo(from: LatLon, to: LatLon): Direction;       // la plus proche des huit
export function requestZone(req: Pick<RouteRequest, "start" | "distance_km" | "via" | "direction">):
  [[number, number], [number, number]];                                 // remplace loopZone, miroir de request_bbox
```

- `requestSummary` : « Boucle de 20 km » et « D+ 600 m visés · vers le nord-ouest · 2 points · sans voiture ». « 1 point » au singulier ; « par un point d'intérêt » disparaît avec des points.
- `PlaceSearch` : champ, bouton, liste des lieux et messages actuels, avec `label` et `onchoose(p, name)`. Même comportement (Entrée ou bouton seulement, Échap).
- `ViaList` : titre « Passer par », lignes « 1 · Bord de l'étang » (sinon « Point placé sur la carte » et ses coordonnées), bouton « Retirer le point 1 », bouton « Ajouter » qui ouvre un `PlaceSearch` ; aide « Clique sur la carte pour en ajouter d'autres. L'ordre de passage est choisi pour toi. ». À 10 points, « Ajouter » est remplacé par « 10 points au plus ».
- `DirectionPicker` : groupe de boutons radio nommé « Direction », huit directions disposées en rose, « Peu importe » choisi par défaut. Boucle seulement.
- Option « Passer par un point d'intérêt » avec au moins un point : désactivée, aide « Tes points de passage remplacent les points d'intérêt ». Le choix mémorisé n'est pas modifié. La demande envoie alors `pois: true`, pour les indiquer sur la fiche, et `ProposalCard` reçoit `poisAsked=false`.
- Points et direction ne sont pas mémorisés d'une visite à l'autre. « Effacer les points » vide aussi « Passer par ».

- [ ] **Step 1: Écrire les tests** — lib : résumé (4 combinaisons), `directionTo` (8 caps, et 350° → nord), `requestZone` (mêmes nombres que les tests Python de la tâche 1). Page :

```ts
test("passer par : lieu cherché ajouté, numéroté, envoyé dans la demande")
test("passer par : retirer le point 1 renumérote les suivants")
test("passer par : 10 points au plus")
test("direction : envoyée en boucle, absente en aller simple, retrouvée au retour en boucle")
test("points posés : option point d'intérêt désactivée, choix mémorisé intact")
test("points posés : pas de mention « sans objectif » sur les fiches")
test("sans point ni direction : corps de la requête identique à aujourd'hui")
```

- [ ] **Step 2: Vérifier l'échec** — `npm test -- parcours Parcours` dans `web/`.
- [ ] **Step 3: Implémenter**, vérifier → PASS.
- [ ] **Step 4: Commit** — `feat(web): points de passage et direction dans le formulaire`.

---

### Task 7: Carte, menu au clic et distance minimale

**Files:**
- Create: `web/src/components/parcours/MapMenu.svelte`
- Modify: `web/src/components/parcours/RouteMap.svelte`, `web/src/routes/Parcours.svelte`, `web/src/test/RouteMapStub.svelte`
- Test: `web/src/routes/Parcours.test.ts`

**Interfaces:**
- `RouteMap` : `onpick(p: LatLon, at: { x: number; y: number })` (pixels dans la carte), `vias: ViaPoint[]`, `sector: { bearing: number; radiusKm: number } | null`.
- `MapMenu` : `{ x, y, title, items: { key: string; label: string; disabled?: boolean }[], onselect(key), onclose }`.

**Comportement du clic**

| Situation | Effet |
|---|---|
| Pas de départ | Place le départ, sans menu |
| Aller simple, pas d'arrivée | Place l'arrivée, sans menu |
| Génération en cours | Rien |
| Sinon | Ouvre le menu à l'endroit du clic ; un menu déjà ouvert se ferme et rien d'autre ne se passe |

- Titre du menu : « À 2,6 km du départ ». Actions en boucle : « Passer par ici », « Partir d'ici », « Aller de ce côté · nord-ouest ». En aller simple : « Passer par ici », « Partir d'ici », « Arriver ici ». À 10 points, « Passer par ici » est désactivé.
- `role="menu"` ; le premier choix prend le focus ; flèches haut et bas, Entrée, Échap. Le menu reste dans la carte près des bords. Il se ferme aussi quand la carte bouge.
- Une action choisie sur l'écran des propositions ramène au formulaire (`editing = true`), les propositions restant accessibles.
- Repères des points : pastilles rondes vertes numérotées, distinctes des numéros de propositions (carrés noirs) ; infobulle « Point 1 · nom ». Cliquer un repère n'ouvre pas le menu.
- Secteur en pointillé (±60°, rayon 0,4 × distance) tant qu'il n'y a pas de tracé.
- Aide sur la carte, départ placé : « Clique sur la carte : passer par là, partir de là… ».
- Distance trop courte : sous le message, si `min_distance_km` est rempli, bouton « Passer à 14 km » qui règle la distance et relance la même demande.

- [ ] **Step 1: Écrire les tests** (la doublure de la carte émet `{lat, lon, x, y}` et recopie `vias` et `sector` en attributs)

```ts
test("premier clic : départ posé, pas de menu")
test("clic suivant : menu, « Passer par ici » ajoute un point")
test("« Partir d'ici » déplace le départ et le mémorise")
test("« Aller de ce côté » choisit la direction la plus proche")
test("aller simple : « Arriver ici » déplace l'arrivée, pas de direction")
test("Échap et second clic ferment le menu sans rien changer")
test("menu au clavier : flèches et Entrée")
test("clic pendant une génération : rien")
test("action depuis les propositions : formulaire ouvert, propositions gardées")
test("distance trop courte : « Passer à 14 km » relance à 14 km")
```

Adapter les tests existants qui déplaçaient le départ d'un second clic : ils passent par « Partir d'ici ».

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `npm test` dans `web/` → tout vert, puis `npm run build`.
- [ ] **Step 3: Commit** — `feat(web): menu au clic sur la carte des parcours`.

---

### Task 8: Recette sur les vraies cartes, README et publication

**Files:**
- Modify: `README.md` (partie « Parcours »), `ROADMAP.md`, `pyproject.toml`, `uv.lock`

- [ ] **Step 1: Mesurer** avec un script jetable sur une copie du cache des cartes (`COACH_HOME` pointé dessus), 20 km / 400 m, « Sans voiture », graines 1 et 2 :

| Cas | Points (lat, lon) | Attendu |
|---|---|---|
| Villers, 1 point | (48.65676, 6.16204) | ≥ 3 conformes, **bloquant** |
| Villers, 3 points | (48.66269, 6.13351) (48.64459, 6.12995) (48.67828, 6.12047) | ≥ 3, **bloquant** |
| Centre, 3 points | (48.69522, 6.22278) (48.69711, 6.17682) (48.6991, 6.20463) | ≥ 3, **bloquant** |
| Centre, 5 points | (48.69996, 6.1483) (48.69461, 6.16658) (48.68373, 6.16227) (48.66736, 6.16929) (48.69627, 6.1627) | ≥ 2 |
| Villers et centre, n / e / s / o | direction seule | ≥ 3, point le plus loin à ±60°, **bloquant** |
| Les quatre cas à points, en Plat | relancés à la distance minimale annoncée | ≥ 1 boucle non rejetée, **bloquant** |
| Tous | | chaque proposition passe par tous les points, et ≤ 12 s, **bloquant** |

Puis `uv run coach parcours-eval --relief` : le verdict sans point ni direction ne doit pas reculer par rapport à la 1.12.0. Un critère bloquant manqué : régler (constantes des tâches 3 et 4 seulement) ; s'il manque toujours, s'arrêter et montrer le tableau à l'athlète.

- [ ] **Step 2: Essayer dans l'application** sur la copie du cache, à l'écran : trois points posés au clic, une direction au clic, une distance trop courte puis le bouton, un aller simple par un point, le menu près d'un bord et en fenêtre étroite.
- [ ] **Step 3: README** — comment poser des points (clic ou recherche, 10 au plus, ordre choisi par l'application), ce que veut dire la distance minimale, la direction (±60°). ROADMAP : ligne cochée « Points de passage et direction ».
- [ ] **Step 4: Tests complets** — `uv run pytest -q`, puis `npm test` dans `web/`.
- [ ] **Step 5: Commit** — `docs: points de passage et direction`.
- [ ] **Step 6: Publier** selon `CLAUDE.md` : version mineure suivante (1.13.0 si master est toujours en 1.12.0). Ne pas suivre la release.
