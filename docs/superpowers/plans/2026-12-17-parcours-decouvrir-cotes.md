# Découvrir les côtes — plan d'implémentation (livraison 3 sur 4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** L'athlète cherche les côtes autour d'un endroit, les filtre, regarde leur profil, et crée une boucle qui en monte une dans le bon sens.

**Architecture:** Le relevé existant (`detect_climbs`) sert une nouvelle demande « côtes », suivie par le même moteur de tâches, qui garde désormais un résultat par type. Une côte imposée devient un point de passage à deux bouts (entrée en bas, sortie en haut) dans `Vias` : réseau, enchaînement et tours la prennent d'un bloc. Côté front, la page Parcours gagne deux onglets qui partagent le départ et la carte ; le suivi d'une tâche est extrait pour servir aux deux.

**Tech Stack:** Python 3.13 (sans nouvelle dépendance), numpy, pytest ; Svelte 5, Leaflet, ECharts, vitest.

**Spec:** `docs/superpowers/specs/2026-12-15-parcours-relief-cotes-design.md`, sections 5.1, 5.6, 5.8, 5.9, 6.1 à 6.3, 7 et 9. L'onglet « Séance de côtes » et le bouton « Séance de côtes ici » appartiennent à la livraison 4 : ils n'apparaissent nulle part avant.

## Global Constraints

- Une demande sans côte donne exactement les mêmes résultats qu'en 1.13.0, à graine égale (avec ou sans points et direction).
- Recherche, distance minimale et côte retrouvée comprises : jamais plus de 12 s après la construction du graphe. L'annulation (`JobCancelled`) est consultée pendant tous les calculs longs.
- Rayon 2 à 10 km, 5 par défaut. La distance d'une côte est celle de son bas au centre, à vol d'oiseau. Côtes de moins de 150 m jamais montrées.
- Filtres : « Courtes et raides » (150 à 400 m, ≥ 8 %), « Longues » (≥ 1 km), « Gros D+ » (≥ 100 m), qui s'ajoutent ; « Sans voiture » (≥ 80 %) restreint. Par défaut : « Gros D+ » et « Sans voiture ».
- Pente : 4-6 % `#e9963f`, 6-9 % `#d4481a`, 9-12 % `#97240f`, > 12 % `#4d0d1c`. La pente est toujours écrite aussi en chiffres.
- Une seule côte imposée à la fois ; elle compte dans les 10 points de passage.
- Textes exacts : « Chercher les côtes » ; « Aucune côte de ce type à 5 km ; voici les plus hautes » ; « Afficher plus » ; « Boucle qui y passe » ; « Côte : Sentier du Goulot » ; « Partir du bas de la côte » ; « Cette côte n'a pas été retrouvée » ; « Côtes autour d'ici » ; « Relevé des côtes ».
- Noms venus d'OpenStreetMap : toujours en texte brut sur la carte (fonction `text()` de `RouteMap`), jamais en HTML.
- Aucune nouvelle dépendance. Tests indépendants de la machine : propriétés vérifiées (côte montée en entier, distance tenue), jamais un tracé ou un nombre de boucles figé sur une vraie carte.
- Commentaires, docstrings et messages en français, constantes nommées en tête de module.
- Tests : `uv run pytest` ; front : `npm test` dans `web/` (`npm ci` d'abord). Sous Git Bash, jamais `python` nu.

## Mesuré avant d'écrire ce plan (copie jetable du moteur et des cartes de Nancy)

| Essai, trois départs (centre, Villers, Maxéville) | Résultat |
|---|---|
| Relevé à 5 km : durée, graphe compris, cartes déjà téléchargées | 7 s (dont 1 s de relevé et de noms) |
| Relevé à 5 km : côtes montrables / avec les filtres par défaut | 620 à 680 / 10 à 14 |
| Relevé à 10 km : côtes, taille envoyée, nœuds | 1 400 ; 1,1 Mo ; 80 000 (donc gardé en mémoire) |
| Côtes retrouvées dans une autre emprise, bouts seuls / bouts et longueur | 93 % / 100 % de même longueur à 2 m près (466 côtes) |
| Côte imposée, 20 km en « max », avant / après le tour de rôle ci-dessous | 0 à 5 boucles (1 en médiane) / 3 à 5 (5 en médiane) |
| Côte imposée, 15 km en plat, 50 % puis 70 % de longueur commune admise | 5 boucles dans 14 cas sur 20, puis 18 sur 20 |
| Côte imposée, relancée à la distance minimale annoncée | au moins une boucle conforme dans les 23 cas |
| Départ en bas, en haut ou au milieu de la côte ; côte et 2 points ; aller simple ; directions | des boucles à chaque fois, 11 s au pire |

Cinq enseignements que la conception n'avait pas, repris dans les tâches :

1. **Les deux bouts ne suffisent pas à retrouver une côte** : deux côtes peuvent partager bas et haut à 50 m près. La demande porte aussi sa longueur (tâches 1 et 2).
2. **L'enchaînement oublie la côte** : les meilleures suites vont vers d'autres côtes, et presque aucune ne monte celle demandée à temps. Les suites gardées sont prises à tour de rôle selon ce qu'elles ont déjà vu (tâche 4).
3. **Une liaison qui redescend la côte pour la remonter gâche tout** : les tronçons de la côte coûtent 20 fois plus cher aux autres liaisons (tâche 4).
4. **Une zone chargée au ras du rayon coupe des côtes** : il faut 2 km de marge pour n'en couper aucune (tâche 1).
5. **Près de la distance minimale, les boucles se ressemblent forcément**, comme avec 3 points : admettre 70 % de longueur commune fait passer de 2 à 5 boucles. Loin d'elle, 50 % suffit et garde de la variété (tâches 3 et 5).

## Précisions apportées à la conception

Elles ne changent aucune décision validée ; à corriger ici si l'une ne convient pas.

- `ClimbRef` porte aussi la longueur (voir 1 ci-dessus).
- Les morceaux de réseau de moins de 3 km sont écartés du relevé : aucune boucle n'y tient.
- « (1) », « (2) » sont attribués dans la liste affichée, par distance au centre. Dans « Passer par », la côte garde son nom seul.
- Avec une côte, quand le plus court tour prend au moins 60 % de la distance demandée, deux propositions peuvent partager 70 % de leur longueur au lieu de 50 %.
- La côte imposée n'est pas gardée d'une visite à l'autre, comme les points. « Boucle qui y passe » ouvre le formulaire sans lancer la recherche.
- Après une recherche de côtes, les boucles, leur GPX et l'envoi sur la montre restent disponibles ; seul l'affichage « Chemins » demande de relancer la génération (il retient le graphe entier en mémoire).
- Sans départ, le premier clic dans Découvrir place le centre, pas le départ.

## Review Focus

1. Départ posé au bas, en haut ou au milieu de la côte imposée → des boucles qui la montent en entier (tâches 3 et 4).
2. Recherche de côtes lancée pendant une génération, puis retour sur Créer → « Génération annulée », et non un chargement sans fin ; les boucles d'une génération *terminée* restent là, GPX compris (tâches 5 et 6).
3. Centre ou rayon modifié sans relancer → la liste affichée reste celle de la dernière recherche, avec son rayon dans les textes, et le bouton « Chercher les côtes » revient (tâche 7).
4. Côte choisie puis filtre qui la masque → la fiche se ferme, rien ne pointe vers une côte absente de la liste (tâche 7).
5. Côte découverte loin du départ, sur un réseau non relié → un message qui le dit, pas « erreur inattendue » (tâche 5).

## Fichiers

| Fichier | Rôle |
|---|---|
| `coach/parcours/orders.py` | `Stop` et `best_stops` : ordres de passage avec un arrêt à deux bouts |
| `coach/parcours/models.py`, `zone.py` | Demandes et réponses, emprises |
| `coach/parcours/climbs.py` | `find_climb` : retrouver une côte |
| `coach/parcours/discover.py` (nouveau) | Côtes prêtes à afficher autour d'un centre |
| `coach/parcours/via.py`, `search.py`, `tours.py` | Côte dans les points imposés et les tours |
| `coach/parcours/network.py`, `chain.py` | Côte dans l'enchaînement |
| `coach/services/parcours.py`, `coach/api/app.py` | Demande « côtes », résultats par type, messages |
| `web/src/lib/job.svelte.ts` (nouveau) | Suivi d'une tâche : lancement, sondage, reprise |
| `web/src/lib/climbs.ts` (nouveau) | Filtres, tri, libellés, couleurs, mini-profil |
| `web/src/components/parcours/JobProgress.svelte` (extrait de `Parcours.svelte`) | Étapes d'une recherche |
| `web/src/components/parcours/{ParcoursTabs,ClimbSearch,ClimbList,ClimbDetail,GradeLegend}.svelte` (nouveaux) | Onglets, réglages, liste, fiche, légende |
| `web/src/components/parcours/{RouteMap,RouteForm,ViaList}.svelte`, `web/src/routes/Parcours.svelte`, `web/src/App.svelte` | Branchement |

---

### Task 1: Demandes, emprises et ordres de passage

**Files:**
- Modify: `coach/parcours/models.py`, `coach/parcours/orders.py`, `coach/parcours/zone.py`
- Test: `tests/parcours/test_models.py`, `test_orders.py`, `test_zone.py`

**Interfaces:**
- Produces :

```python
# orders.py
@dataclass(frozen=True)
class Stop:
    """Arrêt imposé ; une côte a deux bouts et une longueur à parcourir entre eux."""
    entry: int
    exit: int
    inner: float = 0.0
def best_stops(dist: Mapping[tuple[int, int], float], start: int, stops: Sequence[Stop], end: int, k: int = 1
               ) -> list[tuple[float, tuple[int, ...]]]
    # (longueur, nœuds du départ à l'arrivée compris, entrée puis sortie de chaque arrêt, sans doublon consécutif)
# models.py
class ClimbRef(BaseModel):     bottom: LatLon; top: LatLon; length_m: float   # > 0, 20 000 au plus
class RouteRequest:            climb: ClimbRef | None = None    # len(via) + côte ≤ VIA_MAX
class RouteResult:             too_far: bool = False            # distance trop courte pour les points ou la côte
def crow_tour_km(start, via, end, climb: ClimbRef | None = None) -> float
class ClimbsRequest(BaseModel): center: LatLon; radius_km: float = 5     # 2 à 10
class ClimbView(BaseModel):
    id: str; name: str; length_m: int; up_m: int
    grade: float               # 3 décimales
    car_free_share: float; forest_share: float   # 2 décimales
    distance_km: float         # du bas au centre, 2 décimales
    bottom: LatLon; top: LatLon
    geometry: list[tuple[float, float]]; profile: list[ProfilePoint]
class ClimbsResult(BaseModel): climbs: list[ClimbView]; message: str | None = None
# zone.py
CLIMBS_MARGIN_KM = 2.0
def climbs_bbox(req: ClimbsRequest) -> Bbox     # carré rayon + marge ; request_bbox contient aussi les bouts de la côte
```

- Sans côte, `best_stops` rend exactement les ordres de `best_orders`. Avec une côte, un ordre et son inverse sont deux ordres différents.
- Message de validation : « 10 points de passage au plus, côte comprise. »

- [ ] **Step 1: Écrire les tests**

```python
# test_orders.py
def test_stops_without_climb_give_the_same_orders():      # 3 graines, k=3 : mêmes longueurs, mêmes nœuds que best_orders
def test_climb_is_entered_at_the_bottom():                # distances asymétriques : la sortie suit toujours l'entrée
def test_both_ways_round_a_climb_are_kept():              # côte + 1 point, k=2 : 2 ordres, longueurs différentes
def test_climb_at_the_start_or_the_end():                 # entrée = départ, puis sortie = départ : pas de doublon consécutif
# test_models.py
def test_climb_counts_as_a_point():                       # 10 points + côte refusés, 9 + côte acceptés
def test_crow_tour_goes_up_the_climb():                   # départ → bas → haut → départ
def test_climbs_radius_bounds():                          # 1.9 et 10.1 refusés ; 5 par défaut
def test_request_without_climb_is_still_valid():
# test_zone.py
def test_climbs_bbox_has_a_margin():                      # rayon 5 → demi-côté 7 km, à 1 m près, à 48° et à 60°
def test_request_bbox_holds_the_whole_climb():            # bas et haut à 2 km des bords
def test_request_bbox_unchanged_without_climb():
```

- [ ] **Step 2: Vérifier l'échec** — `uv run pytest tests/parcours/test_orders.py tests/parcours/test_models.py tests/parcours/test_zone.py -q`.
- [ ] **Step 3: Implémenter** — `best_stops` appelle `best_orders` sur des rangs d'arrêts, `dist[a, b]` valant « sortie de a → entrée de b, plus `inner` de b » ; `best_orders` gagne un paramètre pour garder les deux sens. Vérifier → PASS.
- [ ] **Step 4: Commit** — `feat(parcours): demandes de côtes et de boucle par une côte`.

---

### Task 2: Côtes à afficher, et côte retrouvée

**Files:**
- Create: `coach/parcours/discover.py`, `tests/parcours/test_discover.py`
- Modify: `coach/parcours/climbs.py`
- Test: `tests/parcours/test_climbs.py`

**Interfaces:**
- Consumes: `ClimbView`, `ClimbRef`, `LatLon` (tâche 1) ; `detect_climbs`, `climb_name`, `_Survey` ; `component_lengths`, `points_of`, `simplify_line`.
- Produces :

```python
# climbs.py
SAME_END_M = 50.0
def find_climb(graph: Graph, ref: ClimbRef, cancelled: Callable[[], bool] = lambda: False) -> Climb | None
# discover.py
SHOWN_MIN_M = 150.0; LINKED_MIN_M = 3000.0
def climbs_around(graph: Graph, center: LatLon, radius_km: float, cancelled=lambda: False) -> list[ClimbView]
    # les plus proches d'abord, id « c1 », « c2 »…
```

- `find_climb` refait pousser (`_Survey.grow`) les graines situées près de la côte, garde celles dont les deux bouts sont à `SAME_END_M` au plus, et rend la plus proche en écart de bouts plus écart de longueur. Elle ne dépend pas de l'ordre du relevé, donc ni de l'emprise ni des autres côtes.

- [ ] **Step 1: Écrire les tests**

```python
# test_climbs.py
def test_climb_is_found_again_in_a_wider_graph():         # mêmes pas (way_id et sens) dans deux emprises
def test_climb_is_found_after_the_start_split_an_edge():  # snap au milieu de la côte : même longueur à 2 m près
def test_length_tells_two_climbs_with_the_same_ends_apart():   # rue directe et lacet : chacune retrouve la sienne
def test_unknown_climb_gives_none():                      # bout à 60 m
def test_find_climb_goes_up():                            # bas et haut échangés dans la référence → None
# test_discover.py
def test_distance_is_from_the_bottom_to_the_center():
def test_radius_applies_to_the_bottom_only():             # haut hors du rayon : gardée ; bas hors du rayon : écartée
def test_short_climbs_are_not_shown():                    # 140 m écartée, 160 m gardée
def test_climbs_on_an_islet_are_not_shown():
def test_profile_goes_up_from_the_bottom():               # km 0 en bas, dernier km = longueur à 20 m près, altitude finale − initiale ≈ D+
def test_nearest_first():
def test_cancelled():
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `uv run pytest tests/parcours/test_climbs.py tests/parcours/test_discover.py -q` → PASS.
- [ ] **Step 3: Commit** — `feat(parcours): côtes autour d'un centre`.

---

### Task 3: Côte imposée dans les points et les tours

**Files:**
- Modify: `coach/parcours/via.py`, `coach/parcours/search.py` (`visits_all`), `coach/parcours/tours.py`
- Test: `tests/parcours/test_via.py`, `test_tours.py`

**Interfaces:**
- Consumes: `Stop`, `best_stops` (tâche 1), `Climb` (tâche 2).
- Produces :

```python
class Vias:
    nodes: tuple[int, ...]        # points de l'athlète, puis bas et haut de la côte (sans le départ ni l'arrivée)
    forced: frozenset[int]        # tronçons sans autre accès, ceux de la côte compris s'il n'y en a pas d'autre
    climb: Climb | None = None
    tight: bool = False           # avec une côte, le plus court tour prend déjà l'essentiel de la distance
    stops: tuple[Stop, ...]       # propriété : points hors de la côte, puis la côte (bas, haut, longueur)
    avoid: frozenset[int]         # propriété : tronçons de la côte hors `forced`, à ne pas prendre ailleurs
    def climbs_it(self, path: Sequence[Step]) -> bool    # tous les pas de la côte, à la suite, vers le haut ; vrai sans côte
def find_vias(graph, start, nodes, end=None, climb: Climb | None = None) -> Vias | None
```

- Un point de l'athlète posé sur la côte est vu en la montant : il ne fait pas un arrêt de plus.
- `visits_all` exige aussi `climbs_it`.
- `_Tours.orders` passe par `best_stops`. `join` et `tight` gardent les pas de la côte tels quels entre bas et haut ; dans `join`, les tronçons de `avoid` partent déjà pénalisés, pour ne pas redescendre la côte avant de la monter. `_with_free_point` n'ajoute jamais de point au milieu de la côte.
- `via_overlap_max` rend 70 % aussi quand `tight` est vrai.
- `trace.check` ne change pas : bas et haut sont dans `nodes`, l'aller-retour y est donc admis sur 300 m.

- [ ] **Step 1: Écrire les tests**

```python
# test_via.py
def test_climb_ends_are_nodes_and_the_climb_is_one_stop():
def test_point_on_the_climb_is_not_another_stop():
def test_climb_in_a_dead_end_is_forced():                 # seul accès : avoid vide, forced contient la côte
def test_climbs_it_needs_the_whole_climb_upwards():       # descente, moitié, deux morceaux séparés → faux
def test_no_climb_changes_nothing():                      # mêmes nodes, forced et stops qu'avant
# test_tours.py, sur hills()
def test_shortest_tour_goes_up_the_climb():
def test_shortest_tour_does_not_go_down_the_climb_first():    # au plus 300 m de la côte repris
def test_tour_with_a_climb_and_a_point():
@pytest.mark.parametrize("where", ["bas", "haut", "milieu"])
def test_start_on_the_climb(where):                       # la côte est montée en entier dans les trois cas
def test_a_loop_exists_at_the_announced_distance_with_a_climb():
def test_overlap_is_wider_when_the_tour_is_tight():
def test_via_routes_go_up_the_climb():                    # aller simple, et arrivée en haut de la côte
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `uv run pytest tests/parcours -q` → PASS, tests existants compris.
- [ ] **Step 3: Commit** — `feat(parcours): tours qui montent une côte choisie`.

---

### Task 4: Côte imposée dans l'enchaînement

**Files:**
- Modify: `coach/parcours/network.py`, `coach/parcours/chain.py`
- Test: `tests/parcours/test_network.py`, `test_chain.py`, `test_relief.py`

**Interfaces:**
- Consumes: `Vias.climb`, `.stops`, `.avoid`, `.climbs_it` (tâche 3).
- Produces : `find_loops(..., vias=…)` accepte une côte sans changer de signature ; `Network.to_via` est rangé par entrée d'arrêt.

**Comportement**
- Réseau : la côte remplace toute autre liaison du bas au haut. Pour toutes les autres liaisons (préparées, directes, second accès), les tronçons de `avoid` coûtent `CLIMB_PENALTY = 20.0` fois plus.
- Enchaînement : un bit par arrêt ; celui de la côte est mis quand une liaison la contient en entier (`climbs_it`). Le reste à parcourir (`ahead`) compte « jusqu'au bas + longueur de la côte + depuis le haut ». Raccords au bas et en haut traités comme à un point imposé.
- Avec une côte seulement, `_options` sert les suites à tour de rôle selon leur nombre d'arrêts vus (la meilleure de chaque groupe, puis la deuxième…), au lieu de l'ordre des valeurs seul.

- [ ] **Step 1: Écrire les tests**

```python
# test_network.py
def test_imposed_climb_is_the_only_leg_between_its_ends():
def test_other_legs_avoid_the_imposed_climb():            # aucune liaison n'en reprend un tronçon quand un autre chemin existe
def test_network_is_unchanged_without_climb():            # étend test_network_is_unchanged_without_via_nor_side
# test_chain.py, sur hills()
@pytest.mark.parametrize("mode", ["target", "max", "flat"])
def test_every_loop_goes_up_the_climb(mode):              # au moins une boucle, climbs_it vrai pour toutes
def test_climb_and_points():                              # 2 points + côte
def test_start_at_either_end_of_the_climb():
def test_climb_in_a_dead_end():
def test_chains_with_the_climb_keep_their_place(monkeypatch):   # BEAM réduit : la côte lointaine est encore montée
def test_loops_are_unchanged_without_climb(monkeypatch):  # _options : même ordre qu'un tri par valeur, avec et sans points
# test_relief.py
def test_climb_goes_to_every_step():                      # doublure Steps : vias transmis au réseau, aux tours, jamais au cercle
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `uv run pytest tests/parcours -q` → PASS.
- [ ] **Step 3: Commit** — `feat(parcours): boucles qui montent une côte choisie`.

---

### Task 5: Service, résultats par type et API

**Files:**
- Modify: `coach/services/parcours.py`, `coach/api/app.py`
- Test: `tests/services/test_parcours.py`, `tests/api/test_parcours_api.py`

**Interfaces:**
- Consumes: tout ce qui précède.
- Produces :

```python
JobKind = Literal["routes", "climbs"]
Stage = Literal["zone", "graphe", "recherche", "cotes"]
def find_climbs(req: ClimbsRequest, *, store=None, progress=…, detail=…, cancelled=…, graphs=None) -> ClimbsResult
class JobState:  kind: JobKind = "routes"; result: RouteResult | ClimbsResult | None
class ParcoursRunner:
    def start(self, req: RouteRequest) -> str
    def start_climbs(self, req: ClimbsRequest) -> str
```

- `POST /api/parcours/climbs` → 202 `{"id"}`. `GET /api/parcours/jobs/{id}` répond aux deux et gagne `kind`.
- Chargement de zone et prise du graphe (`GraphCache`) communs aux deux demandes : une seule fonction, plus de copie.
- Runner : lancer une demande annule celle qui tourne, quel que soit son type. Les deux derniers jobs **de chaque type** sont connus ; GPX et noms de fichiers sont gardés pour le dernier job « routes », même après une recherche de côtes. La couche des chemins n'est gardée que pour le tout dernier job.
- La côte est retrouvée (`find_climb`) après les accroches, d'abord dans le réseau relié au départ. L'échéance part avant cette recherche.
- Après `shortest_tour`, `Vias.tight` est mis si ce tour fait au moins `TIGHT_SHARE = 0.6` de la distance demandée, avec une côte seulement.

| Cas | Réponse |
|---|---|
| Côte introuvable | erreur « Cette côte n'a pas été retrouvée » |
| Trouvée, mais sur un réseau non relié au départ | erreur « Cette côte n'est pas reliée au départ par des chemins praticables » |
| Côte trop loin à vol d'oiseau pour la distance | résultat sans proposition, « Cette côte est trop loin : il faut plus de 24 km », `too_far` |
| Ni la côte ni un point seuls, mais leur tour à vol d'oiseau | résultat sans proposition, « Cette côte et tes points sont trop éloignés les uns des autres : il faut plus de 24 km », `too_far` |
| Un point plus loin que la côte, hors d'atteinte | erreur d'aujourd'hui, « Le point 2 est trop loin : … » |
| Distance minimale dépassée | « Il faut au moins 14 km pour passer par cette côte » (avec points : « par tes 2 points et cette côte »), `min_distance_km`, `too_far` |
| Au-delà de 60 km | « Cette côte est trop loin de ton départ pour une boucle » (avec points : « Cette côte et tes points sont trop loin… »), `too_far` |
| Aucune boucle | « Aucune boucle de 20 km par cette côte ; essaie une autre distance ou retire-la » (avec points : « … par tes 2 points et cette côte ; essaie une autre distance ou retire un point ») |
| Aucun aller simple | « Aucun itinéraire praticable par cette côte » |
| Relevé vide | `climbs=[]`, « Aucune côte à 5 km » |

`too_far` vaut aussi pour des points sans côte (distance minimale dépassée) ; leurs textes ne changent pas, et un point trop loin à vol d'oiseau reste une erreur.

- [ ] **Step 1: Écrire les tests** — un par ligne du tableau, plus :

```python
def test_found_climbs_can_be_imposed():                   # find_climbs, puis generate_routes avec chaque ClimbRef rendu : montée en entier
def test_climb_search_then_loop_reuses_the_zone():        # une seule construction du graphe
def test_climb_search_keeps_the_loops_and_their_gpx():
def test_climb_search_cancels_a_running_generation():     # état « cancelled » encore lisible, pas 404
def test_new_generation_drops_the_previous_gpx_only():    # les côtes restent
def test_paths_layer_is_kept_for_the_last_job_only():
def test_climb_stages_in_order():                         # zone, graphe, cotes
def test_relaunch_at_the_announced_distance_with_a_climb():
def test_tight_only_with_a_climb_and_a_short_distance(monkeypatch):
# API
def test_post_climbs(): def test_climbs_radius_is_checked(): def test_job_state_has_its_kind():
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `uv run pytest -q` → tout vert.
- [ ] **Step 3: Commit** — `feat(parcours): recherche de côtes et boucle par une côte dans l'API`.

---

### Task 6: Suivi de tâche partagé et calculs de la page

**Files:**
- Create: `web/src/lib/job.svelte.ts`, `web/src/lib/climbs.ts`, `web/src/components/parcours/JobProgress.svelte`
- Modify: `web/src/lib/api.ts`, `web/src/lib/parcours.ts`, `web/src/routes/Parcours.svelte`
- Test: `web/src/lib/job.test.ts`, `web/src/lib/climbs.test.ts`, `web/src/lib/parcours.test.ts`

**Interfaces:**
- Produces :

```ts
// api.ts : ClimbRef, ClimbsRequest, ClimbView (« Climb »), ClimbsResult ; RouteRequest.climb?: ClimbRef ; RouteResult.too_far?: boolean
export type JobState<R = RouteResult> = { kind?: "routes" | "climbs"; result: R | null; stage: … | "cotes" | null; … };
api.parcoursClimbs(req: ClimbsRequest): Promise<{ id: string }>
// job.svelte.ts
export class JobTracker<Req, Res> {
  constructor(opts: { key: string; start: (req: Req) => Promise<{ id: string }>; ondone?: (job: JobState<Res>) => void });
  job: JobState<Res> | null; request: Req | null; error: unknown; readonly running: boolean;
  launch(req: Req): Promise<void>; resume(): void; destroy(): void;
}
// climbs.ts
export type ClimbFilters = { steep: boolean; long: boolean; high: boolean; carFree: boolean };
export const DEFAULT_FILTERS: ClimbFilters;                 // high et carFree
export type ClimbSort = "near" | "steep" | "long" | "high";
export const SORTS: { key: ClimbSort; label: string }[];    // « Les plus proches », « Les plus raides », « Les plus longues », « Le plus de D+ »
export function pickClimbs(all: Climb[], f: ClimbFilters, sort: ClimbSort): { climbs: Climb[]; fallback: boolean };
export function climbLabels(shown: Climb[]): Map<string, string>;         // id → « Rue des Prés (2) »
export const GRADE_BANDS: { from: number; label: string; color: string }[];
export function gradeColor(grade: number): string;
export function climbFacts(c: Climb): string;               // « 1,2 km · +123 m · à 1,8 km » ; « 350 m » sous 1 km
export function miniProfile(c: Climb, width: number, height: number): string;   // points d'une polyligne SVG
export function climbRef(c: Climb): ClimbRef;
// parcours.ts
export const CLIMB_STEPS: typeof STEPS;                     // zone, graphe, « Relevé des côtes »
export type ImposedClimb = { ref: ClimbRef; name: string; grade: number; geometry: [number, number][] };
```

- `JobTracker` reprend tel quel le comportement actuel : sondage chaque seconde, deux reprises après une panne passagère, réponse d'une ancienne tâche ignorée, 404 oublié en silence à la reprise. Clés `sessionStorage` : `parcours.job` et `parcours.request` inchangées pour les boucles ; `parcours.climbs.job` et `parcours.climbs.request` pour les côtes.
- Aucun des trois types coché : toutes les côtes (restreintes par « Sans voiture »). Liste vide : `fallback` vrai et les 10 plus gros D+ de toute la recherche, dans cet ordre.
- `requestSummary` : « 1 côte · 2 points ». `requestZone` reste le miroir de `request_bbox`, côte comprise.

- [ ] **Step 1: Écrire les tests** — `climbs.test.ts` : chaque filtre à ses bornes (149/150/400/401 m, 7,9/8 %, 999/1000 m, 99/100 m, 79/80 %), union des types, repli, quatre tris, doublons numérotés par distance même triés autrement, une couleur par bande (5,9/6/9/12 %), mini-profil d'une côte plate ou d'un seul point. `parcours.test.ts` : résumé et emprise avec côte (mêmes nombres que la tâche 1). `job.test.ts` (horloge simulée) :

```ts
test("suit une tâche jusqu'à son résultat")
test("deux suivis gardent chacun leur tâche et leur demande")
test("panne passagère : deux reprises, puis erreur")
test("tâche inconnue à la reprise : oubliée sans message")
test("tâche annulée par une autre recherche : le suivi s'arrête")
test("réponse d'une tâche remplacée : ignorée")
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `npm test` dans `web/` : tout vert. `Parcours.test.ts` passe **sans modification** : l'extraction ne change rien à la page.
- [ ] **Step 3: Commit** — `refactor(web): suivi de tâche partagé, calculs sur les côtes`.

---

### Task 7: Onglets et panneau « Découvrir les côtes »

**Files:**
- Create: `web/src/components/parcours/ParcoursTabs.svelte`, `ClimbSearch.svelte`, `ClimbList.svelte`
- Modify: `web/src/App.svelte`, `web/src/routes/Parcours.svelte`, `web/src/components/Icon.svelte` (icône `mountain`)
- Test: `web/src/App.test.ts`, `web/src/routes/Parcours.climbs.test.ts` (nouveau)

**Interfaces:**
- Consumes: tâche 6.
- Produces : `Parcours` reçoit `tab: "creer" | "cotes"` ; `App` le tire de l'adresse (`#/parcours`, `#/parcours/cotes`), la page restant montée. `ClimbSearch` : `center`, `centerName`, `radius` (bindable), `dirty`, `busy`, `oncenter(p, name)`, `onsearch()`. `ClimbList` : `climbs`, `filters` et `sort` (bindables), `selected`, `radiusKm`, `onselect(id)`.

**Comportement**
- Onglets : liens sous le titre, `aria-current="page"`. Le menu de gauche reste actif dans les deux. Changer d'onglet ferme le menu de la carte et garde formulaire, boucles, côtes, filtres et côte choisie.
- Centre : le départ tant que l'athlète n'en choisit pas un autre ; le changer ne touche pas au départ. Nom du lieu, « Ton départ », ou « Point placé sur la carte ». Bouton « Changer le centre » (recherche de lieu) ; « Revenir au départ » s'il en diffère.
- Rayon : curseur 2 à 10, pas de 1, valeur écrite « 5 km ».
- « Chercher les côtes » visible tant que centre ou rayon diffère de la dernière recherche (donc aussi avant la première) ; désactivé sans centre.
- Pendant la recherche : `JobProgress` avec « Relevé des côtes ».
- Résultats : filtres en boutons `aria-pressed`, « 13 côtes », tri, 50 lignes puis « Afficher plus » (50 de plus). Ligne : mini-profil coloré selon la pente, nom, faits, pente. Choisir une ligne la marque `aria-pressed`.
- Repli : message avec le rayon **recherché**, sans tri.
- Menu de la carte dans Créer : « Côtes autour d'ici », en dernier ; ouvre l'onglet centré sur ce point, sans lancer.

- [ ] **Step 1: Écrire les tests**

```ts
// App.test.ts
test("#/parcours/cotes ouvre Découvrir, menu Parcours actif ; retour arrière vers Créer")
// Parcours.climbs.test.ts
test("centre : le départ par défaut ; en choisir un autre ne change pas le départ mémorisé")
test("sans départ : premier clic sur la carte, centre placé, départ toujours vide")
test("chercher envoie centre et rayon ; le bouton disparaît, puis revient si le rayon change")
test("rayon changé sans relancer : liste et textes de la dernière recherche")
test("filtres par défaut, ajout de « Longues », retrait de « Sans voiture », sans nouvelle requête")
test("aucune côte de ce type : message et 10 plus hautes")
test("plus de 50 côtes : « Afficher plus »")
test("côtes de même nom numérotées")
test("choisir une côte puis la masquer par un filtre : plus de côte choisie")
test("changer d'onglet garde la saisie, les boucles et les côtes")
test("recherche de côtes pendant une génération : « Génération annulée » dans Créer")
test("« Côtes autour d'ici » ouvre Découvrir centré, sans lancer")
test("retour sur la page : dernières côtes reprises")
test("aucun bouton ni lien « Séance de côtes »")
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `npm test` dans `web/` → tout vert.
- [ ] **Step 3: Commit** — `feat(web): onglet Découvrir les côtes`.

---

### Task 8: Côtes sur la carte et fiche

**Files:**
- Create: `web/src/components/parcours/ClimbDetail.svelte`, `GradeLegend.svelte`
- Modify: `web/src/components/parcours/RouteMap.svelte`, `web/src/routes/Parcours.svelte`, `web/src/test/RouteMapStub.svelte`
- Test: `web/src/routes/Parcours.climbs.test.ts`

**Interfaces:**
- `RouteMap` gagne :

```ts
climbs?: { id: string; name: string; grade: number; geometry: [number, number][] }[];
climb?: string | null;                                   // côte choisie
circle?: { center: LatLon; radiusKm: number } | null;
onclimb?: (id: string) => void;
oncircle?: (center: LatLon) => void;                     // repère du centre déplacé
```

- `ClimbDetail` : `climb`, `label`, `hoverKm`, `onhover(km)`, `actions` (Snippet).

**Comportement**
- Côtes de la liste filtrée, toutes, sur un calque canvas (1 400 au plus) : trait coloré selon la pente, zone de clic élargie à 8 px ; infobulle en texte brut. Cliquer une côte la choisit et n'ouvre pas le menu. Choisie : liseré blanc, trait plus épais.
- Cercle en pointillé et repère au centre, déplaçable à la souris et au doigt ; aide « Glisse le repère pour explorer ailleurs ». Relâcher change le centre, sans lancer.
- La carte se cadre sur le cercle à l'arrivée des résultats, puis seulement si la côte choisie sort de la vue.
- Clic ailleurs : menu « Centrer ici » et « Partir d'ici ».
- Légende « Pente moyenne » dans un coin, dans l'onglet Découvrir seulement. Boucles, points et secteur ne s'y affichent pas ; le départ, si.
- Fiche sous la carte : nom, longueur, D+, pente moyenne, sans voiture, profil (`ElevationProfile`) ; survol du profil et tracé liés, comme pour une boucle.

- [ ] **Step 1: Écrire les tests** (la doublure recopie `climbs`, `climb` et `circle` en attributs, et émet `climbclick` et `circlemove`)

```ts
test("la carte montre les côtes filtrées, et seulement dans Découvrir")
test("cliquer une côte sur la carte la choisit dans la liste et ouvre sa fiche")
test("fiche : longueur, D+, pente, part sans voiture")
test("déplacer le cercle change le centre, pas le départ, sans lancer")
test("menu de Découvrir : « Centrer ici » et « Partir d'ici »")
test("survol du profil d'une côte : point sur la carte")
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `npm test`, puis `npm run build` dans `web/`.
- [ ] **Step 3: Commit** — `feat(web): côtes sur la carte, fiche et profil`.

---

### Task 9: « Boucle qui y passe »

**Files:**
- Modify: `web/src/components/parcours/{ClimbDetail,ViaList,RouteForm,RouteMap}.svelte`, `web/src/routes/Parcours.svelte`
- Test: `web/src/routes/Parcours.climbs.test.ts`, `Parcours.test.ts`

**Interfaces:**
- Consumes: `ImposedClimb`, `climbRef` (tâche 6), fiche (tâche 8), `too_far` (tâche 5).
- `ViaList` et `RouteForm` gagnent `climb: ImposedClimb | null` et `onremoveclimb()` ; `RouteMap` gagne `imposed: ImposedClimb | null`.

**Comportement**
- Le bouton règle « Boucle », impose la côte (en remplaçant la précédente), ouvre Créer sur le formulaire et laisse les propositions accessibles. Rien n'est lancé.
- « Passer par » montre d'abord « Côte : Sentier du Goulot » avec ses faits et « Retirer la côte », puis les points numérotés. Côte et points : 10 au plus. Déjà 10 points : bouton désactivé, aide « 10 points de passage au plus : retires-en un ».
- La côte remplace les points d'intérêt, comme un point. « Effacer les points » la retire aussi. En aller simple, elle est envoyée aussi.
- Carte de Créer : côte imposée tracée dans sa couleur, sous le tracé choisi.
- Résultat sans proposition avec `too_far` et une côte dans la demande : bouton « Partir du bas de la côte », à côté de « Passer à 14 km » ; il place le départ au bas et relance la même demande. Absent si le départ y est déjà (50 m).
- Nom et tracé gardés avec la demande (`parcours.climb` en `sessionStorage`), pour l'affichage au retour sur la page.

- [ ] **Step 1: Écrire les tests**

```ts
test("« Boucle qui y passe » : onglet Créer, côte dans « Passer par », rien de lancé")
test("la demande envoie climb {bottom, top, length_m}, sans id ni nom")
test("une seule côte : la seconde remplace la première")
test("retirer la côte : demande identique à aujourd'hui")
test("10 points posés : bouton désactivé et expliqué")
test("côte trop loin : « Partir du bas de la côte » déplace le départ et relance")
test("côte trop loin, départ déjà au bas : pas de bouton")
test("points trop loin sans côte : pas de bouton")
test("résumé : « 1 côte · 2 points »")
test("retour sur la page : nom de la côte gardé")
```

- [ ] **Step 2: Vérifier l'échec, implémenter, vérifier** — `npm test`, puis `npm run build` dans `web/`.
- [ ] **Step 3: Commit** — `feat(web): boucle qui passe par une côte choisie`.

---

### Task 10: Recette sur les vraies cartes, README et publication

**Files:**
- Modify: `README.md` (partie « Parcours »), `ROADMAP.md`, la conception du 2026-12-15, `pyproject.toml`, `uv.lock`

- [ ] **Step 1: Mesurer** avec un script jetable, sur une **copie** du dossier de données (`COACH_HOME` pointé dessus, jamais l'original), depuis le centre (48.6936, 6.1834), Villers (48.6660, 6.1300) et Maxéville (48.7130, 6.1600) :

| Cas | Attendu |
|---|---|
| Sans côte : 6 demandes (simple, 1 et 3 points, direction, plat, max), graines 1 et 2, limites de temps levées dans les deux versions | tracés identiques à la 1.13.0, **bloquant** |
| Relevé à 5 km, filtres par défaut | ≥ 8 côtes par départ ; recherche ≤ 10 s, cartes en cache |
| Chaque côte relevée, retrouvée depuis l'emprise d'une boucle de 20 km | 100 % de même longueur à 2 m près, **bloquant** |
| 8 côtes par départ (4 à gros D+, 2 courtes, 2 longues), 20 km « max » | ≥ 3 conformes, **bloquant** |
| Les mêmes, 15 km plat, si la distance minimale est ≤ 12 km | ≥ 3 conformes |
| Les mêmes, relancées à la distance minimale annoncée | ≥ 1 boucle non rejetée, **bloquant** |
| Toutes les propositions | côte montée en entier dans le bon sens, et ≤ 12 s, **bloquant** |

Un critère bloquant manqué : régler les constantes des tâches 3 et 4 seulement ; s'il manque toujours, s'arrêter et montrer le tableau à l'athlète.

- [ ] **Step 2: Essayer dans l'application** sur la copie, à l'écran : chercher, filtrer, glisser le centre, choisir une côte sur la carte et dans la liste, « Boucle qui y passe », une côte trop loin puis « Partir du bas de la côte », retour arrière du navigateur, GPX d'une boucle après une recherche de côtes, fenêtre étroite, thème sombre.
- [ ] **Step 3: README** — paragraphe « Découvrir les côtes » : centre et rayon, filtres et leurs seuils, boucle imposée dans le bon sens, « Partir du bas de la côte ». **ROADMAP** : ligne cochée « Découvrir les côtes ». **Conception** : 5.8 (zone du relevé) et 7 (longueur dans `ClimbRef`) complétées, avec la date de la mesure.
- [ ] **Step 4: Tests complets** — `uv run pytest -q`, puis `npm test` dans `web/`.
- [ ] **Step 5: Commit** — `docs: découvrir les côtes`.
- [ ] **Step 6: Publier** selon `CLAUDE.md` : version mineure suivante (1.14.0 si master est toujours en 1.13.0). Ne pas suivre la release.
