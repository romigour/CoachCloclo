# Génération des boucles par le relief — plan d'implémentation (livraison 1 sur 4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Les boucles atteignent le D+ demandé quand le terrain le permet, en partant des côtes repérées autour du départ ; sinon la page annonce le meilleur D+ trouvé.

**Architecture:** Un relevé des côtes (`climbs.py`) fournit des montées. `network.py` en tire des points et les liaisons entre eux, chemins gardés en mémoire. `chain.py` enchaîne les liaisons en faisceau et fait contrôler les boucles par `check`. `relief.py` orchestre : enchaînement, recherche en cercle actuelle en secours, montée refaite, meilleures boucles hors tolérance. Le service appelle `find_loops` à la place de `search_loops`, et garde le dernier graphe en mémoire.

**Tech Stack:** Python 3 (sans nouvelle dépendance), pytest ; Svelte 5, vitest.

**Spec:** `docs/superpowers/specs/2026-12-15-parcours-relief-cotes-design.md`, sections 5.1 à 5.5, 5.9 et 9. Les livraisons 2 (points de passage, direction), 3 (découvrir les côtes) et 4 (séance de côtes) auront chacune leur plan, écrit sur les interfaces réellement livrées ici.

## Global Constraints

- Conformité inchangée : distance ±5 %, D+ ±15 % (±30 m sous 200 m), reprise ≤ 10 % (≤ 25 % avec une montée refaite), demi-tour rejeté sauf à l'objectif (aller-retour ≤ 300 m dans chaque sens). `check` reste le seul juge.
- Durée de la recherche : 10 s visées, jamais plus de 12 s après la construction du graphe, propositions comprises.
- Montée refaite : seulement s'il reste moins de 3 boucles conformes **après** la recherche en cercle ; Cible et Max seulement ; une même côte 2 fois au plus ; redescente avec au plus 35 % en commun.
- Ordre d'affichage : conformes sans montée refaite, puis conformes avec, puis hors tolérance.
- Textes exacts : « 800 m visés : 640 m au mieux depuis ce départ » ; « Montée de Chemin d'Abron faite 2 fois ».
- Deux boucles proposées ne partagent jamais plus de 50 % de leur longueur ; au plus 5 propositions.
- L'annulation (`JobCancelled`) est consultée pendant tous les calculs longs.
- Pas de nouvel écran. L'aller simple (`search_a_to_b`) n'est pas touché.
- Commentaires, docstrings et messages en français, constantes nommées en tête de module, comme le reste de `coach/parcours`.
- Tests : `uv run pytest` ; front : `npm test` dans `web/`.

## Review Focus

1. Départ dans un quartier plat, D+ demandé hors d'atteinte → des boucles « Hors tolérance » et l'avis « au mieux », jamais une page vide (tâche 6).
2. D+ faible demandé en terrain vallonné (6 km / 150 m) → des boucles conformes, pas seulement les plus hautes (tâche 4).
3. Petite zone ou peu de chemins (village, îlot) où l'enchaînement ne trouve rien → au moins autant de boucles qu'aujourd'hui (tâche 6).
4. Relancer une génération pendant qu'une autre calcule → aucune erreur, aucun graphe partagé entre les deux (tâche 7).
5. Vider le cache ou installer un pack puis relancer → les nouvelles cartes sont utilisées, pas le graphe gardé (tâche 7).

## Fichiers

| Fichier | Rôle |
|---|---|
| `coach/parcours/climbs.py` (nouveau) | Relevé des côtes et leur nom |
| `coach/parcours/network.py` (nouveau) | Choix des points, liaisons, montées à refaire |
| `coach/parcours/chain.py` (nouveau) | Enchaînement en faisceau, tri et contrôle des candidats |
| `coach/parcours/relief.py` (nouveau) | `find_loops` : ordre des étapes et partage du temps |
| `coach/parcours/graph_cache.py` (nouveau) | Dernier graphe gardé en mémoire |
| `coach/parcours/search.py` | Reste la recherche en cercle et le classement ; `control` extrait |
| `coach/parcours/trace.py`, `models.py` | Plafond de reprise en paramètre, montées refaites |
| `coach/services/parcours.py` | Appel de `find_loops`, avis « au mieux », graphe gardé |
| `coach/parcours/evaluation.py`, `coach/cli.py` | Cas de relief, comparaison à la recherche actuelle, verdict |
| `web/src/lib/{api,parcours}.ts`, `web/src/components/parcours/ProposalCard.svelte` | Ligne « Montée … faite 2 fois » |

---

### Task 1: Relevé des côtes

**Files:**
- Create: `coach/parcours/climbs.py`
- Modify: `tests/parcours/factories.py` (ajout de `ProfileGrid`)
- Test: `tests/parcours/test_climbs.py`

**Interfaces:**
- Produces, dans `coach/parcours/climbs.py` :

```python
@dataclass(frozen=True)
class Climb:
    bottom: int                # nœud du bas
    top: int                   # nœud du haut
    steps: tuple[Step, ...]    # du bas vers le haut
    length_m: float
    up_m: float
    car_free_share: float      # part de longueur, au sens de appeal.is_car_free_class
    forest_share: float

    @property
    def grade(self) -> float: ...   # up_m / length_m

def detect_climbs(graph: Graph, cancelled: Callable[[], bool] = lambda: False) -> list[Climb]
def climb_name(graph: Graph, steps: Sequence[Step]) -> str
```

- Produces, dans `factories.py` : `ProfileGrid(xs: list[float], alts: list[float])`, sous-classe de `FlatGrid` dont l'altitude est `np.interp(x, xs, alts)` (x en m à l'est de `ORIGIN`).

- [ ] **Step 1: Écrire les tests**

```python
def ends(g): return {(c.bottom, c.top) for c in detect_climbs(g)}

def line(*xs, tags=None):
    """Un way par intervalle, nœuds 1, 2, 3… aux abscisses xs."""
    return OsmData([way(i, [i, i + 1], [(a, 0), (b, 0)], tags)
                    for i, (a, b) in enumerate(zip(xs, xs[1:]), 1)], [])

def test_straight_ramp_is_one_climb():
    [c] = detect_climbs(build_graph(straight_osm(600), RampGrid(0.08)))
    assert (c.bottom, c.top) == (1, 2)
    assert c.length_m == pytest.approx(600, rel=1e-3) and c.up_m == pytest.approx(48, rel=1e-2)
    assert c.grade == pytest.approx(0.08, rel=1e-2) and c.car_free_share == 1

def test_short_flat_does_not_split_but_long_flat_does():
    short = build_graph(line(0, 300, 330, 630), ProfileGrid([0, 300, 330, 630], [0, 24, 24, 48]))
    long = build_graph(line(0, 300, 500, 800), ProfileGrid([0, 300, 500, 800], [0, 24, 24, 48]))
    assert ends(short) == {(1, 4)} and ends(long) == {(1, 2), (3, 4)}

def test_gentle_ends_are_trimmed():
    g = build_graph(line(0, 200, 500), ProfileGrid([0, 200, 500], [0, 5.4, 29.4]))  # 2,7 % puis 8 %
    assert ends(g) == {(2, 3)}

def test_oneway_is_not_climbed_backwards():
    g = build_graph(straight_osm(600, {"highway": "path", "oneway:foot": "-1"}), RampGrid(0.08))
    assert detect_climbs(g) == []

@pytest.mark.parametrize(("length", "slope"), [(80, 0.10), (500, 0.03)])
def test_too_short_or_too_gentle(length, slope):
    assert detect_climbs(build_graph(straight_osm(length), RampGrid(slope))) == []

def test_climb_mostly_inside_another_is_dropped():
    osm = OsmData([way(1, [1, 2], [(0, 0), (400, 0)]), way(2, [2, 3], [(400, 0), (500, 0)]),
                   way(3, [2, 4], [(400, 0), (496, 60)])], [])
    assert ends(build_graph(osm, RampGrid(0.08))) == {(1, 3)}

def test_result_is_sorted_by_climb_and_deterministic():
    g = build_graph(grid_osm(), HillGrid(60, 1600))
    ups = [c.up_m for c in detect_climbs(g)]
    assert ups == sorted(ups, reverse=True) and detect_climbs(g) == detect_climbs(g)

def test_cancelled():
    with pytest.raises(JobCancelled):
        detect_climbs(build_graph(grid_osm(), HillGrid(60, 1600)), cancelled=lambda: True)
```

Noms : une côte formée d'un way « Rue Courte » de 100 m puis « Chemin d'Abron » de 300 m → `"Chemin d'Abron"` ; une côte de 600 m sans nom avec une route « Rue des Lilas » parallèle à 50 m → `"Près de Rue des Lilas"` ; la même route à 500 m → `"Côte de 600 m"`.

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_climbs.py -q` → erreur d'import.

- [ ] **Step 3: Implémenter `detect_climbs`**

Constantes : `MIN_LENGTH_M = 100`, `MIN_GRADE = 0.04`, `END_GRADE = 0.03`, `FOLLOW_GRADE = 0.025`, `SHORT_M = 40`, `SHORT_GRADE = -0.02`, `SEED_MIN_M = 30`, `SAME_STREET_BONUS = 0.03`, `CAR_FREE_BONUS = 0.02`, `SHARED_MAX = 0.5`.

1. Pente signée de chaque pas `(arête, sens)` : `(up_m − down_m) / length_m`, 0 sous 5 m, opposée dans l'autre sens. Un pas à rebours d'une arête `oneway` n'existe pas.
2. Un pas peut **prolonger** une côte si sa pente ≥ `FOLLOW_GRADE`, ou s'il fait moins de `SHORT_M` avec une pente ≥ `SHORT_GRADE`.
3. Graines : pas de pente ≥ `MIN_GRADE` et de longueur ≥ `SEED_MIN_M`, triés par (−pente × longueur, id, sens). Une graine dont l'arête appartient déjà à une côte gardée est ignorée.
4. Depuis la graine, prolonger vers le haut puis vers le bas, sans repasser par un nœud : à chaque nœud, le pas de plus grande pente + `SAME_STREET_BONUS` (même `way_id`, ou même `name` non nul que le pas courant) + `CAR_FREE_BONUS` (`is_car_free_class`).
5. Retirer aux deux bouts les pas de pente < `END_GRADE`. Garder si longueur ≥ `MIN_LENGTH_M`, `up_m / length_m` ≥ `MIN_GRADE`, et au plus `SHARED_MAX` de la longueur sur des arêtes déjà prises.
6. Trier par (−`up_m`, `bottom`, `top`). Consulter `cancelled` toutes les 500 graines, et une fois au début.

- [ ] **Step 4: Implémenter `climb_name`** — le nom de voie de plus grande longueur cumulée ; sinon `f"Près de {nom}"` pour l'arête nommée la plus proche du milieu de la côte, à `NEAR_STREET_M = 300` au plus (`graph._candidates`, départage par id) ; sinon `f"Côte de {m} m"`, arrondi à la dizaine.

- [ ] **Step 5: Vérifier** — `uv run pytest tests/parcours/test_climbs.py -q` → PASS.

- [ ] **Step 6: Commit** — `git add coach/parcours/climbs.py tests/parcours/` puis `feat(parcours): relevé des côtes du graphe`.

---

### Task 2: Contrôle et classement des montées refaites

**Files:**
- Modify: `coach/parcours/trace.py` (`check`, `Check`, `to_proposal`), `coach/parcours/models.py`, `coach/parcours/search.py` (`_LoopSearch._control`, `_rank_key`, `_ahead_rule`)
- Test: `tests/parcours/test_trace.py`, `tests/parcours/test_search.py`

**Interfaces:**
- Produces :

```python
# trace.py
def check(graph, path, req, objective_node=None, reuse_max: float = REUSE_MAX_LOOP) -> Check
# Check gagne : repeated_climbs: list[tuple[str, int]]  (nom, nombre de fois), vide par défaut
# models.py
class RepeatedClimb(BaseModel): name: str; times: int
# RouteProposal gagne : repeated_climbs: list[RepeatedClimb] = []
# search.py : corps actuel de _LoopSearch._control, qui l'appelle désormais
def control(graph: Graph, path: list[Step], start: int, req: RouteRequest,
            target: Target | None, pois: list[Poi], reuse_max: float = REUSE_MAX_LOOP) -> Check
```

- [ ] **Step 1: Écrire les tests**

```python
# test_trace.py
def test_reuse_max_can_be_raised():
    g, path = lollipop(2000)  # 1 500 m repris au-delà du tronc, sur 8 000
    assert check(g, path, loop_req(km=8)).rejected
    c = check(g, path, loop_req(km=8), reuse_max=0.25)
    assert c.conforming and c.reused_share == pytest.approx(1500 / 8000, rel=1e-3)

def test_proposal_carries_repeated_climbs():
    c = check(square(), SQUARE, loop_req(km=4))
    c.repeated_climbs = [("Chemin d'Abron", 2)]
    p, _ = to_proposal(square(), SQUARE, c, "p1", "loop")
    assert p.repeated_climbs == [RepeatedClimb(name="Chemin d'Abron", times=2)]

# test_search.py
@pytest.mark.parametrize("req", [loop_req(6, d_plus=100), loop_req(6, mode="max")])
def test_repeated_climb_ranks_between_conforming_and_off_tolerance(req):
    twice = ([(0, True)], mk_check(repeated_climbs=[("X", 2)], appeal_share=0.9))
    plain = ([(1, True)], mk_check(appeal_share=0.1))
    off = ([(2, True)], mk_check(conforming=False, issues=["x"]))
    assert rank([twice, off, plain], req) == [plain, twice, off]

def test_repeated_climb_with_objective_is_not_ahead():
    twice = ([(0, True)], mk_check(repeated_climbs=[("X", 2)], objective=objective_poi(0)))
    plain = ([(1, True)], mk_check())
    assert rank([twice, plain], loop_req(6, d_plus=100)) == [plain, twice]
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_trace.py tests/parcours/test_search.py -q` → les nouveaux tests échouent seuls.

- [ ] **Step 3: Implémenter** — `_rank_key` reçoit `bool(c.repeated_climbs)` juste après `not c.conforming`, dans ses branches de boucle. `_ahead_rule` rend faux si `c.repeated_climbs`. `control` reprend le corps de `_control` sans en changer le comportement.

- [ ] **Step 4: Vérifier** — `uv run pytest tests/parcours -q` → PASS, tests existants non modifiés.

- [ ] **Step 5: Commit** — `feat(parcours): montées refaites dans le contrôle et le classement`.

---

### Task 3: Points et liaisons

**Files:**
- Create: `coach/parcours/network.py`, `tests/parcours/helpers.py`
- Modify: `tests/parcours/factories.py`, `tests/parcours/test_search.py`
- Test: `tests/parcours/test_network.py`

`helpers.py` reçoit les aides de `test_search.py` qui servent aussi aux nouveaux tests, et `test_search.py` les importe : `never`, `loop_req`, `mk_check`, `nodes_of`, `objective_poi`, `CENTER`, `BIG`, `BIG_CENTER`, `VIEW`, `big_grid`, `dead_end`, `tiny_grid`. S'y ajoute `hills(amplitude=60, wavelength_m=1600)` : `grid_osm()` sur `HillGrid`.

**Interfaces:**
- Consumes: `detect_climbs`, `Climb` (tâche 1) ; de `search.py` : `_base_cost`, `_params`, `_fixed_relief`, `_reachable`, `_up`, `_length` ; `node_scores`.
- Produces :

```python
@dataclass(frozen=True, eq=False)
class Leg:
    id: int
    a: int                      # nœud de départ
    b: int                      # nœud d'arrivée
    length_m: float
    up_m: float
    cost: float                 # coût de la demande (classe, attrait, forêt, relief en Plat)
    path: tuple[Step, ...]
    edges: frozenset[int]
    after: int | None = None    # montée refaite : admise seulement juste après la liaison de cet id
    climb: tuple[Step, ...] = ()  # montée refaite : pas de la montée, pour la nommer

@dataclass
class Network:
    start: int
    points: list[int]            # départ compris
    legs: dict[int, list[Leg]]   # par nœud de départ, sans les retours au départ
    home: dict[int, list[Leg]]   # retours au départ : 1 ou 2 variantes par nœud

def build_network(graph: Graph, start: int, req: RouteRequest, deadline: float,
                  cancelled: Callable[[], bool], rng: random.Random,
                  targets: Sequence[int] = ()) -> Network
```

- Produces, dans `factories.py` : `foothill_osm(trail_m: float, climb_tags=None) -> OsmData` : nœud 1 en (0, 0) ; route résidentielle 1 → 2 de 2 000 m ; sentier 1 → 4 → 2 long de `trail_m` ; sentier 2 → 3 (ou `climb_tags`) de (2000, 0) à (2600, 0). Dans les tests, `foothill(...)` en construit le graphe avec `ProfileGrid([0, 2000, 2600], [0, 0, 48])`.

- [ ] **Step 1: Écrire les tests**

```python
def net_of(g, start, req, **kw):
    return build_network(g, start, req, time.monotonic() + 30, never, Random(1), **kw)

def test_climb_is_a_leg():
    g = foothill(2800)
    [c] = detect_climbs(g)
    legs = [l for l in net_of(g, 1, loop_req(10, d_plus=100)).legs[2] if l.b == 3]
    assert [l.path for l in legs] == [c.steps]

def test_legs_are_continuous_and_measured():
    g = hills()
    net = net_of(g, CENTER, loop_req(6, d_plus=150))
    for l in [x for v in (*net.legs.values(), *net.home.values()) for x in v]:
        assert nodes_of(g, list(l.path), l.a)[-1] == l.b
        assert l.length_m == pytest.approx(search._length(g, list(l.path)))
        assert l.up_m == pytest.approx(search._up(g, list(l.path)))
        assert l.edges == {e for e, _ in l.path}

def test_direct_variant_only_when_15_percent_shorter():
    def lengths(trail):
        net = net_of(foothill(trail), 1, loop_req(10, d_plus=100))
        return ([round(l.length_m, -1) for l in net.legs[1] if l.b == 2],
                [round(l.length_m, -1) for l in net.home[2]])
    assert lengths(2800) == ([2800, 2000], [2800, 2000])
    assert lengths(2200) == ([2200], [2200])

def test_targets_are_points_and_points_are_capped():
    net = net_of(hills(), CENTER, loop_req(8, d_plus=300), targets=[grid_node(3, 3)])
    assert CENTER in net.points and grid_node(3, 3) in net.points
    assert len(net.points) <= MAX_POINTS + 1

def test_hilly_zone_keeps_ordinary_points():
    # Sans eux, seules les boucles les plus hautes seraient possibles.
    g = hills(); ends = {n for c in detect_climbs(g) for n in (c.bottom, c.top)}
    assert len(set(net_of(g, CENTER, loop_req(6, d_plus=150)).points) - ends) >= 20

@pytest.mark.parametrize("car_free", [True, False])
def test_road_climb_kept_only_without_car_free(car_free):
    g = foothill(2800, climb_tags={"highway": "residential"})
    req = loop_req(10, d_plus=100).model_copy(update={"terrain": TerrainPrefs(car_free=car_free)})
    assert (3 in net_of(g, 1, req).points) is not car_free

def test_past_deadline_gives_fewer_points_and_no_error():
    net = build_network(hills(), CENTER, loop_req(6, d_plus=150), time.monotonic() - 1, never, Random(1))
    assert all(l.b in net.home for v in net.legs.values() for l in v)

def test_cancelled():  # cancelled=lambda: True → JobCancelled
```

Ajouter : liaison directe par une route `oneway:foot=yes` de 1 vers 2 → présente dans `legs[1]`, absente de `home[2]` ; deux appels de même graine → mêmes `points` et mêmes `path`.

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_network.py -q`.

- [ ] **Step 3: Choisir les points**

Constantes : `MAX_POINTS = 180`, `FLAT_POINTS = 160`, `MAX_CLIMBS = 70`, `REGULAR_POINTS_GENTLE = 80`, `REGULAR_POINTS_STEEP = 40`, `GENTLE_M_PER_KM = 25`, `POINT_RANGE = 0.40`, `CLIMB_MIN_UP_M = 30`, `CLIMB_MIN_CAR_FREE = 0.70`, `SAME_CLIMB_M = 250`, `CELL_M = 300`.

- Nœuds admis : atteignables, à `POINT_RANGE × distance` au plus du départ à vol d'oiseau, touchant une arête sans `no_waypoint` (et sans voiture si l'option est cochée).
- **Cible et Max** : bas et haut des `MAX_CLIMBS` meilleures côtes, triées par `up_m × min(1, pente / 0.10)` ; `up_m ≥ CLIMB_MIN_UP_M`, les deux bouts admis en distance, part sans voiture ≥ `CLIMB_MIN_CAR_FREE` si l'option est cochée ; une seule côte par couple de cases de `SAME_CLIMB_M` (bas, haut). Puis des nœuds réguliers, `REGULAR_POINTS_GENTLE` si la cible est d'au plus `GENTLE_M_PER_KM`, sinon (et en Max) `REGULAR_POINTS_STEEP` : le mieux noté (`node_scores`) de chaque case d'une grille agrandie jusqu'à tenir dans ce nombre. Puis, jusqu'à `MAX_POINTS`, des sommets et creux tirés par `rng.sample` : nœud le plus haut (le plus bas) d'une case de `CELL_M`, au moins égal (au plus égal) à ceux des 8 cases voisines.
- **Plat** : seulement des nœuds réguliers, `FLAT_POINTS` au plus.
- Le départ et `targets` s'ajoutent toujours.

Les nœuds réguliers sont indispensables aux D+ faibles : sans eux, tous les points sont des sommets ou des creux. Mesuré à Maxéville avec 0, 40 puis 80 nœuds réguliers : 0, 0, 4 boucles conformes pour 6 km / 100 m ; 2, 3, 4 pour 10 km / 250 m. À l'inverse, pour 20 km / 600 m depuis Villers : 4, 7, 3. D'où les deux valeurs.

- [ ] **Step 4: Calculer les liaisons**

Constantes : `LEG_SHARE = 0.35`, `FLAT_LEG_SHARE = 0.30`, `LEG_MIN_M, LEG_MAX_M = 2500, 9000`, `LEG_SHORTEST_M = 200`, `DIRECT_GAIN = 0.15`.

- Un Dijkstra par point, sur le coût de la demande : relief neutre en Cible et Max, terme « plat » actuel (`K_FLAT`) en Plat. On n'étend plus un nœud au-delà de `min(max(part × distance, LEG_MIN_M), LEG_MAX_M)`. Une liaison par point atteint à au moins `LEG_SHORTEST_M`, chemin reconstruit aussitôt.
- Précalculer les arcs `(voisin, coût, longueur, montée, arête, sens)` par nœud : c'est ce qui divise la durée par deux ou trois.
- Une côte retenue remplace la liaison de son bas à son haut.
- **Liaison directe** : un Dijkstra depuis le départ avec le coût `length_m × PROFILES["soft"][cls]`. Si le chemin obtenu est plus court que la liaison normale d'au moins `DIRECT_GAIN`, il s'ajoute en seconde variante, avec son coût dans la demande ; à l'envers pour le retour, sauf s'il contient une arête `oneway`.
- Ordre des points traités : départ, `targets`, côtes par rang, autres. L'échéance et l'annulation sont consultées entre deux points et toutes les 2 048 extractions. À l'échéance, on s'arrête ; les liaisons vers un point sans retour au départ sont retirées.

- [ ] **Step 5: Vérifier** — `uv run pytest tests/parcours/test_network.py -q` → PASS.

- [ ] **Step 6: Commit** — `feat(parcours): points et liaisons entre les côtes`.

---

### Task 4: Enchaînement

**Files:**
- Create: `coach/parcours/chain.py`
- Test: `tests/parcours/test_chain.py`

**Interfaces:**
- Consumes: `Network`, `Leg` ; `control`, `overlap`, `_cancel_backtracks`, `cut_lollipops`, `_d_plus_tol`, `LOOP_OVERLAP_MAX`, `SPUR_MAX_M` ; `Target` ; `climb_name`.
- Produces :

```python
@dataclass
class ChainResult:
    conforming: list[Candidate]  # distincts entre eux et de `kept`
    near: list[Candidate]        # Cible : distance tenue, D+ hors tolérance, les plus proches d'abord

def chain_loops(graph: Graph, net: Network, req: RouteRequest, targets: dict[int, Target],
                pois: list[Poi], rng: random.Random, deadline: float, cancelled: Callable[[], bool],
                *, pool: int, kept: Sequence[Candidate] = (), redo: bool = False) -> ChainResult
```

- [ ] **Step 1: Écrire les tests** (`run(g, start, req, **kw)` construit le réseau puis enchaîne, graine 1, échéance 30 s, `pool=10`)

```python
def test_target_met_on_hills():  # HillGrid(60, 1600)
    res = run(hills(60, 1600), CENTER, loop_req(8, d_plus=500))
    assert len(res.conforming) >= 3
    for _, c in res.conforming:
        assert c.conforming and abs(c.d_plus_m - 500) <= 75
        assert c.distance_km == pytest.approx(8, rel=0.05) and c.reused_share <= 0.10

def test_low_target_met_on_hills():
    assert len(run(hills(40, 1600), CENTER, loop_req(6, d_plus=150)).conforming) >= 3

def test_max_climbs_more_than_circle_search():
    g = hills(60, 1600); req = loop_req(6, mode="max")
    circle = search_loops(g, CENTER, req, time.monotonic() + 8, never, Random(1))
    assert best_up(run(g, CENTER, req).conforming) > best_up(circle)   # prototype : 441 contre 382

def test_flat_stays_as_flat_as_circle_search():
    g = hills(40, 1200); req = loop_req(6, mode="flat")
    circle = search_loops(g, CENTER, req, time.monotonic() + 8, never, Random(1))
    assert low_up(run(g, CENTER, req).conforming) <= low_up(circle)    # prototype : 28 contre 34

def test_unreachable_target_gives_near_loops():
    res = run(hills(40, 1600), CENTER, loop_req(8, d_plus=600))
    assert res.conforming == [] and res.near
    assert all(not c.conforming and not c.rejected for _, c in res.near)
    gaps = [abs(c.d_plus_m - 600) for _, c in res.near]
    assert gaps == sorted(gaps) and res.near[0][1].d_plus_m >= 370

def test_loops_are_distinct_also_from_kept():
    g = hills(60, 1600); req = loop_req(8, d_plus=500)
    first = run(g, CENTER, req).conforming
    both = first[:2] + run(g, CENTER, req, kept=first[:2]).conforming
    assert all(overlap(g, a, b) <= 0.5 for (a, _), (b, _) in combinations(both, 2))

def test_same_seed_same_loops(): ...           # deux appels, mêmes chemins
def test_cancelled(): ...                      # JobCancelled
def test_past_deadline_returns_quickly(): ...  # échéance passée : ChainResult vide, sans erreur
```

Objectifs, sur `big_grid()` et `dead_end()` : avec `VIEW`, une boucle conforme a `objective == VIEW` et ce point dans `pois` ; trois belvédères → au plus une boucle par objectif ; `dead_end(200, stub=True)` → boucle conforme qui fait demi-tour en 99 ; `dead_end(450)` → aucune boucle avec objectif.

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_chain.py -q`.

- [ ] **Step 3: Implémenter l'enchaînement**

Constantes : `BEAM = 3000`, `BRANCH_SHARE = 1 / 12`, `OBJECTIVE_SHARE = 0.5`, `PER_OBJECTIVE_SHARE = 0.2`, `UP_RATIO = 0.93`, `TRUNK_MARGIN_M = 400`, `JITTER = 0.08`, `BEAM_TIME_SHARE = 0.6`, `REDO_REUSE_MAX = 0.25`.

`D` = distance demandée (m), `U*` = cible / `UP_RATIO`. Un état est une suite de liaisons avec sa longueur `L`, son D+ `U`, son coût `C`, sa reprise `R`. À chaque tour, chaque état est prolongé par chaque liaison `l` de son dernier point, sauf si :

- `l.b` est déjà visité (hors montée refaite), ou `l.after` ne désigne pas la dernière liaison ;
- l'aller-retour au raccord (pas communs à rebours entre la dernière liaison et `l`) dépasse la moitié de `l`. Sinon sa longueur et son D+ sont retirés de `L` et `U`. À un nœud d'objectif il n'est pas retiré, et doit faire ≤ `SPUR_MAX_M` dans chaque sens ;
- `l.b` est un second objectif ;
- `L + plus court retour > 1,08 D` ;
- `R` > plafond de reprise × `D` + `TRUNK_MARGIN_M`. `R` augmente de la longueur commune de `l` avec chaque liaison précédente, moins l'aller-retour retiré.

Valeur d'un état (plus petite = meilleure), plus `rng.random() × JITTER` :

| Objectif | Valeur |
|---|---|
| Cible | `3 × |U − U*/D × L| / U* + 0,15 × C/L` |
| Max | `−20 × U/L + 0,1 × C/L` |
| Plat | `20 × U/L + 0,1 × C/L` |

On garde les `BEAM` meilleurs : au plus `BRANCH_SHARE` par couple de premiers points ; avec des objectifs, `OBJECTIVE_SHARE` au plus pour les états qui en contiennent un, dont `PER_OBJECTIVE_SHARE` au plus par objectif, et le reste pour les autres. Chaque état gardé d'au moins 2 liaisons est **fermé** avec chaque variante de `home` ; la boucle est retenue si sa longueur est à ±5 % et si sa reprise, moins le tronc de départ (commun à la première et à la dernière liaison, 500 m au plus), tient dans le plafond. Cette dernière condition compte : sans elle, 8 km plat au centre de Nancy perd son temps sur des boucles que `check` rejette (1 boucle au lieu de 8). Le faisceau s'arrête à `BEAM_TIME_SHARE` du temps restant ; échéance et annulation sont consultées tous les 500 états, et avant chaque contrôle.

Mémoriser par couple de liaisons l'aller-retour au raccord et la longueur commune : ces deux calculs dominent sinon.

- [ ] **Step 4: Implémenter le tri et le contrôle**

1. Cible : d'abord les boucles dont `U × rapport` tient dans la tolérance, triées par `C/L + R/D`. Max et Plat : toutes, par D+ décroissant ou croissant. Avec des objectifs, les boucles qui en contiennent un passent avant, dans 60 % du temps restant au plus, et une seule est retenue par objectif.
2. Avant d'assembler, écarter une boucle **semblable** à une déjà retenue : somme des longueurs de ses liaisons communes avec elle (mémorisée par liaison) > 0,6 × la plus courte. C'est le réglage qui évite de perdre du temps sur des milliers de boucles presque identiques.
3. Assembler, `_cancel_backtracks`, puis `cut_lollipops` si la distance reste à ±5 %. Vérifier `overlap ≤ LOOP_OVERLAP_MAX`, puis `control`, avec `reuse_max=REDO_REUSE_MAX` si `redo`.
4. `rapport` vaut `UP_RATIO`, puis la moyenne D+ contrôlé / `U` après 3 contrôles.
5. Avec `redo`, seules les boucles contenant une montée refaite comptent, et `repeated_climbs = [(climb_name(graph, l.climb), 2)]` pour chacune.
6. `near` : en Cible, si moins de 3 conformes, contrôler jusqu'à 6 boucles distinctes au D+ le plus proche de la cible.

- [ ] **Step 5: Vérifier** — `uv run pytest tests/parcours/test_chain.py tests/parcours/test_search.py -q` → PASS.

- [ ] **Step 6: Commit** — `feat(parcours): enchaînement des côtes en boucles`.

---

### Task 5: Montées refaites

**Files:**
- Modify: `coach/parcours/network.py`, `tests/parcours/factories.py`
- Test: `tests/parcours/test_network.py`, `tests/parcours/test_chain.py`

**Interfaces:**
- Produces: `add_repeats(graph: Graph, net: Network, req: RouteRequest, deadline: float, cancelled: Callable[[], bool]) -> int` : ajoute à `net.legs[b]` des liaisons `b → b` (descendre autrement, puis remonter) et rend leur nombre.
- Produces, dans `factories.py` : `one_hill_osm() -> OsmData` avec `ProfileGrid([-2000, 0, 1000], [0, 0, 100])` :

```python
[way(1, [1, 2], [(0, 0), (1000, 0)], {"highway": "path", "name": "Chemin du Mont"}),
 way(2, [1, 5, 2], [(0, 0), (500, 400), (1000, 0)]), way(5, [5, 6], [(500, 400), (500, 460)]),
 way(3, [1, 10], [(0, 0), (0, -1500)]), way(4, [10, 11], [(0, -1500), (-1500, -1500)]),
 way(6, [11, 12], [(-1500, -1500), (-1500, 0)]), way(7, [12, 1], [(-1500, 0), (0, 0)])]
```

- [ ] **Step 1: Écrire les tests**

```python
def test_repeat_goes_down_another_way():
    g, net = one_hill_net()                     # REQ = loop_req(10.5, d_plus=200), départ 1
    assert add_repeats(g, net, REQ, FAR, never) >= 1
    climb = next(l for l in net.legs[1] if l.b == 2)
    r = next(l for l in net.legs[2] if l.after == climb.id)
    assert (r.a, r.b) == (2, 2) and r.climb == climb.path
    assert r.up_m == pytest.approx(100, rel=0.05)
    assert r.length_m == pytest.approx(2281, rel=0.01)   # 1 281 m de descente, 1 000 m de montée

def test_no_repeat_without_another_way_down():
    g = foothill(2800); req = loop_req(10, d_plus=100)   # la côte 2 → 3 est un cul-de-sac
    assert add_repeats(g, net_of(g, 1, req), req, FAR, never) == 0

def test_hill_climbed_twice_meets_target():
    g, net = one_hill_net(); add_repeats(g, net, REQ, FAR, never)
    res = chain_loops(g, net, REQ, {}, [], Random(1), FAR, never, pool=5, redo=True)
    _, c = res.conforming[0]
    assert c.repeated_climbs == [("Chemin du Mont", 2)]
    assert 0.10 < c.reused_share <= 0.25 and abs(c.d_plus_m - 200) <= 30

def test_without_repeat_the_target_is_out_of_reach():
    g, net = one_hill_net()
    assert chain_loops(g, net, REQ, {}, [], Random(1), FAR, never, pool=5).conforming == []
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_network.py tests/parcours/test_chain.py -q`.

- [ ] **Step 3: Implémenter `add_repeats`**

Constantes : `REPEAT_MAX = 60`, `REPEAT_MIN_UP_M = 40`, `REPEAT_MIN_GRADE = 0.05`, `REPEAT_MAX_M = 2500`, `REPEAT_SAME_MAX = 0.35`, `REPEAT_LONGER_MAX = 2.5`.

Liaisons qui tiennent ces trois premiers seuils, par `pente × min(up_m, 120)` décroissant, une seule par sommet. Descente : `_astar` de `b` vers `a`, les arêtes de la montée pénalisées par `LOOP_REUSE_PENALTY`. Écarter si plus de `REPEAT_SAME_MAX` de la montée est en commun, ou si la descente dépasse `REPEAT_LONGER_MAX` × la montée. Chemin = `_cancel_backtracks(descente + montée)`, longueur et D+ mesurés sur ce chemin. Comme la liaison suit obligatoirement la montée (`after`), une côte est montée deux fois au plus.

- [ ] **Step 4: Vérifier** — même commande → PASS.

- [ ] **Step 5: Commit** — `feat(parcours): refaire une montée en dernier recours`.

---

### Task 6: Orchestration et branchement dans le service

**Files:**
- Create: `coach/parcours/relief.py`
- Modify: `coach/services/parcours.py`
- Test: `tests/parcours/test_relief.py`, `tests/services/test_parcours.py`

**Interfaces:**
- Consumes: tout ce qui précède ; `search_loops`, `rank`, `_select`, `LOOP_POOL_FACTOR`, `LOOP_MIN_PROPOSALS`, `OBJECTIVE_TRIES_FACTOR`.
- Produces :

```python
# relief.py
SEARCH_LIMIT_S = 11.5   # laisse une demi-seconde pour écrire les propositions
def find_loops(graph, start, req, deadline, cancelled, rng, pois=None, stats=None) -> list[Candidate]
                        # même signature et même contrat que search_loops
# services/parcours.py
def d_plus_notice(req: RouteRequest, proposals: list[RouteProposal]) -> str | None
def generate_routes(..., loop_search: Callable | None = None)   # None : find_loops
```

- [ ] **Step 1: Écrire les tests de `find_loops`**

Ordre des étapes, avec `chain_loops`, `search_loops`, `add_repeats` et `build_network` remplacés dans `relief` par des espions qui notent leur appel :

```python
def test_enough_loops_stops_there():        # 3 conformes : ["network", "chain"]
def test_circle_runs_before_repeats():      # 1 conforme, cercle 0 : ["network", "chain", "circle", "repeats", "chain"]
def test_circle_enough_skips_repeats():     # 1 conforme, cercle 2 distinctes : pas de "repeats"
def test_flat_never_repeats():              # Plat, 0 partout : ["network", "chain", "circle"]
def test_count_below_three_is_enough():     # count=1, 1 conforme : ["network", "chain"]
def test_circle_leaves_time_for_repeats():  # échéance reçue par le cercle ≤ échéance − 1,9 s pour un budget de 12 s
```

Résultats réels :

```python
def test_off_tolerance_fills_up_to_three():      # HillGrid(40, 1600), 8 km / 600 m
    out = find(...); assert 1 <= len(out) <= 3 and not any(c.conforming for _, c in out)
def test_small_zone_falls_back_to_circle():      # tiny_grid(3), 20 km : 1 boucle marquée, comme aujourd'hui
def test_repeat_served_when_nothing_else_conforms():  # one_hill_osm, 10,5 km / 200 m : 1re proposition conforme, avec montée refaite
def test_same_seed_same_result(): ...
def test_stats_count_objective_targets(): ...    # mêmes valeurs que search_loops
def test_within_time_budget():                   # 6 km sur la grille : moins de 5 s
```

- [ ] **Step 2: Écrire les tests du service**

```python
@pytest.mark.parametrize(("ups", "expected"), [
    ([640, 590], "800 m visés : 640 m au mieux depuis ce départ"),
    ([], None),
])
def test_d_plus_notice(ups, expected): ...       # propositions non conformes, 20 km pour 20 demandés
def test_no_notice_when_one_conforms(): ...      # None
def test_no_notice_when_distance_is_the_problem(): ...  # 15 km pour 20 demandés : None
def test_notice_takes_the_closest_when_target_too_low(): ...  # 50 visés, [130, 180] : « 130 m au mieux »
def test_unreachable_target_gives_proposals_and_notice():     # bout en bout, HillGrid, 8 km / 600 m
```

Adapter l'existant : `svc.search_loops` devient `svc.find_loops` dans les `monkeypatch`. Les deux tests qui remplaçaient `_LoopSearch.objective` remplacent `svc.find_loops` par une fonction qui appelle la vraie avec `pois=None`, puis met `stats["objective_targets"] = 1`. Les autres assertions restent telles quelles : elles garantissent que la zone réelle de Fontainebleau donne toujours 3 à 5 boucles.

- [ ] **Step 3: Vérifier l'échec** — `uv run pytest tests/parcours/test_relief.py tests/services/test_parcours.py -q`.

- [ ] **Step 4: Implémenter `find_loops`**

Le temps `T` jusqu'à l'échéance se partage ainsi : liaisons jusqu'à `0,5 T`, enchaînement et cercle jusqu'à `10/12 T`, montées refaites jusqu'à `T`.

1. Objectifs : `diverse_order(objective_candidates(...))[: OBJECTIVE_TRIES_FACTOR × count]` ; `stats["objective_targets"]` = nombre de candidats.
2. `build_network`, puis `chain_loops(pool = LOOP_POOL_FACTOR × count)`.
3. Moins de `min(3, count)` conformes : `search_loops` (avec `pois`), dont on ajoute les conformes distinctes ; ses hors tolérance vont en réserve avec `near`. Sauter l'étape s'il reste moins de 0,5 s.
4. Toujours moins, en Cible ou Max : `add_repeats` puis `chain_loops(redo=True, kept=…)`.
5. `_select(rank(conformes))`. S'il y en a moins de `min(3, count)`, compléter avec les hors tolérance distinctes classées par `rank` : jusqu'à 3 propositions en Cible, une seule en Plat et Max, comme aujourd'hui.

- [ ] **Step 5: Brancher le service** — échéance `SEARCH_LIMIT_S` pour une boucle, `SEARCH_BUDGET_S` pour un aller simple. `d_plus_notice` : Cible, aucune conforme, au moins une proposition à ±5 % de la distance ; valeur = D+ le plus proche de la cible parmi celles-là. Cet avis passe avant ceux des points d'intérêt.

- [ ] **Step 6: Vérifier** — `uv run pytest -q` → tout passe.

- [ ] **Step 7: Commit** — `feat(parcours): boucles construites à partir du relief`.

---

### Task 7: Graphe gardé en mémoire

**Files:**
- Create: `coach/parcours/graph_cache.py`
- Modify: `coach/services/parcours.py` (`generate_routes`, `ParcoursRunner`)
- Test: `tests/parcours/test_graph_cache.py`, `tests/services/test_parcours.py`

**Interfaces:**
- Produces :

```python
@dataclass
class ZoneGraph: bbox: Bbox; graph: Graph; pois: list[Poi]; complete: bool

class GraphCache:
    def __init__(self, max_nodes: int = 100_000, keep_s: float = 900.0)
    def take(self, bbox: Bbox) -> tuple[ZoneGraph | None, int]  # (zone retirée du cache, jeton)
    def give(self, zone: ZoneGraph, token: int) -> None
    def forget(self) -> None
# generate_routes(..., graphs: GraphCache | None = None)
```

La conception annonçait 200 000 nœuds. Mesuré : environ 5 Ko par nœud, soit 1 Go gardé. La limite passe à 100 000 (500 Mo au pire, 320 à 380 Mo pour Nancy), rendus après 15 minutes sans génération.

- [ ] **Step 1: Écrire les tests**

```python
def test_take_removes_and_give_returns(): ...        # take → zone ; second take → None ; give ; take → zone
def test_only_a_containing_zone_is_reused(): ...     # emprise demandée débordant d'un côté → None, la zone reste gardée
def test_give_after_forget_is_ignored(): ...         # jeton pris avant forget() → rien n'est gardé
def test_too_large_or_incomplete_is_not_kept(): ...  # max_nodes dépassé ; complete=False (cartes anciennes)
def test_released_after_keep_time(): ...             # keep_s=0.05 → None après 0,2 s
```

Service :

```python
def test_second_generation_reuses_the_graph(): ...       # store.load appelé 1 fois pour 2 générations, mêmes étapes affichées
def test_graph_given_back_when_search_fails(): ...       # JobCancelled ou ParcoursError après la construction
def test_concurrent_jobs_never_share_a_graph(): ...      # 2e job lancé pendant la recherche du 1er : id(graph) différents
def test_clear_cache_and_packs_forget_the_graph(): ...   # clear_cache() ; puis hold() : load rappelé
def test_job_started_before_hold_does_not_keep_graph(): ...
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_graph_cache.py tests/services/test_parcours.py -q`.

- [ ] **Step 3: Implémenter** — verrou interne, une seule zone, jeton incrémenté par `forget()`, minuterie démon relancée à chaque `give`. Dans `generate_routes`, les accroches se font sur le graphe pris ; il est rendu dans un `finally`, quelle que soit l'issue. Les étapes « zone » et « graphe » restent annoncées. `ParcoursRunner` possède le cache ; `clear_cache`, l'entrée et la sortie de `hold` appellent `forget`.

- [ ] **Step 4: Vérifier** — `uv run pytest -q` → PASS.

- [ ] **Step 5: Commit** — `feat(parcours): garder le graphe de la dernière zone`.

---

### Task 8: Ligne « Montée … faite 2 fois »

**Files:**
- Modify: `web/src/lib/api.ts` (`RouteProposal.repeated_climbs?: { name: string; times: number }[]`), `web/src/lib/parcours.ts`, `web/src/components/parcours/ProposalCard.svelte`
- Test: `web/src/lib/parcours.test.ts`, `web/src/routes/Parcours.test.ts`

**Interfaces:**
- Produces: `repeatLine(p: RouteProposal): string`, vide sans montée refaite (champ absent compris : un résultat gardé d'une version précédente).

- [ ] **Step 1: Écrire les tests**

```ts
test("repeatLine", () => {
  const twice = (name: string) => repeatLine({ ...plain, repeated_climbs: [{ name, times: 2 }] });
  expect(twice("Chemin d'Abron")).toBe("Montée de Chemin d'Abron faite 2 fois");
  expect(twice("Près de Rue des Lilas")).toBe("Montée près de Rue des Lilas faite 2 fois");
  expect(twice("Côte de 450 m")).toBe("Côte de 450 m faite 2 fois");
  expect(repeatLine(plain)).toBe("");
});
```

Deux montées refaites : séparées par « · ». Dans `Parcours.test.ts` : la fiche affiche la ligne ; l'avis « 800 m visés : 640 m au mieux depuis ce départ » apparaît au-dessus des propositions.

- [ ] **Step 2: Vérifier l'échec** — `npm test` dans `web/`.
- [ ] **Step 3: Implémenter** — un `<span class="sub">` après les parts, comme `natureLine`.
- [ ] **Step 4: Vérifier** — `npm test` → PASS.
- [ ] **Step 5: Commit** — `feat(web): montée refaite signalée sur la fiche`.

---

### Task 9: Évaluation, réglage et verdict

**Files:**
- Modify: `coach/parcours/evaluation.py`, `coach/cli.py` (`parcours-eval`)
- Test: `tests/parcours/test_evaluation.py`

**Interfaces:**
- Consumes: `generate_routes(loop_search=…)`, `find_loops`, `search_loops`.
- Produces :

```python
@dataclass(frozen=True)
class EvalCase: start: str; km: float; d_plus_m: int | None   # None : Plat
RELIEF_STARTS = {"nancy-centre": (48.6936, 6.1834), "villers": (48.6660, 6.1300), "maxeville": (48.7130, 6.1600)}
RELIEF_CASES: list[EvalCase]     # par départ : plat 8, 12, 21 ; 20/400 ; 20/600 ; et Maxéville 6/100, 10/250 (17 cas)
@dataclass
class CaseResult: case: EvalCase; engine: Literal["relief", "cercle"]; pois: bool; conforming: int
                  objectives: int; d_plus: list[int]; notice: str | None; search_s: float
def evaluate_relief(store, cases=RELIEF_CASES, seeds=(1, 2, 3), warn=…) -> list[CaseResult]
@dataclass
class Criterion: label: str; blocking: bool; ok: bool; detail: str
def verdict(results: list[CaseResult]) -> list[Criterion]
```

- CLI : `coach parcours-eval --relief` affiche les résultats par cas, puis le verdict. Code de sortie 1 si un critère bloquant manque.

- [ ] **Step 1: Écrire les tests de `verdict`** sur des résultats fabriqués. Nombre de boucles d'un cas = médiane sur les graines.

| Critère | Bloquant | Tenu si |
|---|---|---|
| 20 km / 600 m | oui | Maxéville ≥ 5 et Villers ≥ 3 |
| Chaque cas, avec et sans point d'intérêt | oui | relief ≥ cercle − 1 |
| Boucles à point d'intérêt, total des cas | oui | relief ≥ cercle |
| Temps | oui | maximum ≤ 12 s |
| 20 km / 600 m au centre | non | ≥ 1 conforme, ou avis « au mieux » ≥ 500 m |
| 20 km / 400 m, trois départs | non | ≥ 3 |
| Plat | non | ≥ 3, et D+ médian ≤ celui du cercle |
| Maxéville 6/100 et 10/250 | non | ≥ 3 |
| Temps habituel | non | médiane ≤ 10 s |

Un test par critère : juste tenu, puis juste manqué. Un test de bout en bout sur `SyntheticStore` avec un seul cas, les deux moteurs.

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `uv run pytest tests/parcours/test_evaluation.py -q` → PASS.

- [ ] **Step 3: Commit** — `feat(parcours): évaluation de la génération par le relief`.

- [ ] **Step 4: Mesurer sur une copie du cache des cartes**

Copier le dossier de données `parcours/` dans un dossier temporaire et y pointer `COACH_HOME`, pour ne rien modifier chez l'athlète. Puis `uv run coach parcours-eval --relief`, en arrière-plan : 17 cas × 3 graines × 2 moteurs × 2 options, soit 35 à 40 minutes.

- [ ] **Step 5: Régler** — seulement les constantes des tâches 3 à 5, dans cet ordre : filtre des boucles semblables, `BEAM`, `MAX_POINTS`, nœuds réguliers, `LEG_SHARE`. Le temps est le point le plus serré : le prototype prend 9 à 15 s sur 20 km dans les dernières mesures (liaisons et recherche), au-dessus de la limite de 12 s. Les liaisons et les boucles semblables en prennent l'essentiel. Noter avant / après de chaque changement gardé. Relancer `uv run pytest -q`. Commit : `perf(parcours): réglage de la génération par le relief`.

- [ ] **Step 6: Décider** — tous les critères bloquants tenus : continuer. Sinon **s'arrêter**, ne rien publier, et montrer le tableau à l'athlète.

---

### Task 10: README et publication

**Files:**
- Modify: `README.md` (partie « Parcours »), `ROADMAP.md`, `pyproject.toml`, `uv.lock`

- [ ] **Step 1: Vérifier à la main** — lancer l'application sur la copie du cache et générer depuis Villers 20 km / 600 m, 20 km / 1 500 m (avis « au mieux ») et 8 km plat ; regarder les tracés sur la carte, puis relancer la même demande (étapes de zone et de graphe instantanées).
- [ ] **Step 2: README** — dire que les boucles partent des côtes autour du départ, ce que signifient « au mieux depuis ce départ » et « faite 2 fois », et que la dernière zone reste en mémoire 15 minutes. ROADMAP : ligne cochée « Génération des boucles par le relief ».
- [ ] **Step 3: Tests complets** — `uv run pytest -q`, puis `npm test` dans `web/`.
- [ ] **Step 4: Commit** — `docs: génération des boucles par le relief`.
- [ ] **Step 5: Publier** selon `CLAUDE.md` : rebase sur `origin/master`, version mineure suivante (1.12.0 si master est toujours en 1.11.0), `uv lock`, commit `chore: version X.Y.Z`, tag, `git push --atomic origin HEAD:master vX.Y.Z`. Ne pas suivre la release.
