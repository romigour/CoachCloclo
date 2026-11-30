# Générateur de parcours

Date : 2026-11-30
Statut : design en relecture

## 1. Intention

Ajouter à CoachCloclo un menu **Parcours** qui génère des traces GPX à partir d'un lieu de départ,
d'une distance, d'un dénivelé et d'une préférence de terrain, n'importe où.

Cette première version est un **générateur autonome**, sans lien avec le plan d'entraînement. Il
sert d'abord de banc d'essai : l'athlète demande un parcours, regarde le résultat sur une carte et
vérifie vite que le GPX correspond à la demande. **À terme**, une séance du plan (sortie longue,
côtes, seuil) demandera elle-même un parcours adapté à ses caractéristiques. L'architecture doit
donc exposer le générateur comme un **service appelable avec des critères**, dont le menu n'est que
le premier client.

Point de départ : la fiche technique de l'appli « Foulée » (artefact
`claude.ai/artifact/1LVMvBkPx76RADEP8xYbpp`). On en reprend la démarche (graphe des chemins,
altitude lissée, recherche A\* à coût par tronçon, boucles par points de passage), en l'améliorant
là où c'est utile (vraie carte, données OSM brutes, contrôle de chaque proposition).

### Ce que « fiable » veut dire (priorité n° 1)

Un tracé est fiable s'il n'a aucun des trois défauts cités par l'utilisateur :

1. **Chemin inexistant ou privé** : il n'emprunte que des voies existantes et ouvertes aux piétons.
2. **Distance ou D+ éloignés de la demande** : il tombe dans une tolérance annoncée.
3. **Allers-retours bizarres** : il ne reprend pas les mêmes tronçons, sauf un court tronc commun
   au départ.

Et, préférence explicite : **privilégier au maximum les chemins sans voiture**.

### Critères de succès

- Depuis le menu Parcours, on choisit un départ, une distance et un objectif de D+, et on obtient
  en moins d'une minute (zone déjà en cache : quelques secondes) **3 à 5 boucles différentes**.
- Chaque proposition affiche une **fiche de contrôle** : distance obtenue / demandée, D+ obtenu /
  demandé, part de chemin repris, part sur route ouverte aux voitures, et un badge « conforme » ou
  « hors tolérance » avec la raison.
- Le tracé s'affiche sur une **vraie carte** interactive, avec le profil d'altitude.
- Le GPX téléchargé s'importe tel quel dans Garmin Connect ou Strava.
- Le D+ annoncé est celui que mesure l'appli (`analyze_gpx`). Sa justesse face au réel est vérifiée
  par le calage (6.6) : écart moyen au D+ Garmin ≤ 10 % sur les sorties de calage.
- Aucune proposition n'emprunte une voie `access=private|no`, `foot=no`, une autoroute ou une voie
  rapide.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs**
- Téléchargement **à la demande** d'une zone autour du départ (chemins OSM + altitude), mise en
  cache locale et réutilisée.
- Génération de **boucles** (départ = arrivée) et d'**itinéraires A→B**. L'A→B de cette version
  relie les deux points par les meilleurs chemins **sans viser de distance** (pas de détour pour
  allonger) ; viser une distance en A→B viendra plus tard.
- Critères : distance, objectif de D+ (valeur cible, « le plus plat possible » ou « le plus de D+
  possible »), préférence de terrain.
- Contrôle automatique de chaque proposition et rejet de celles qui violent les règles de fiabilité.
- Carte interactive, profil d'altitude, export GPX.
- Un service Python (`generate_routes(request) -> RouteResult`) indépendant de l'HTTP, réutilisable
  plus tard par les séances.

**Non-objectifs (cette version)**
- Lien avec les séances du plan, Claude ou l'historique d'entraînement.
- Pétales, recherche de côtes, séances de côtes ou de seuil (prévus plus tard, sur le même graphe).
- Envoi du parcours sur la montre comme « course » Garmin (téléchargement GPX seulement).
- Génération dans la version mobile en lecture seule (le menu n'y apparaît pas).
- Mémoire des tracés déjà proposés d'une session à l'autre, historique des parcours en base.
- Édition manuelle du tracé (déplacer un point, forcer un chemin).

**Anti-objectifs** (échec même si « ça marche »)
- Une proposition passe sur un chemin privé ou interdit aux piétons.
- Une proposition hors tolérance est présentée comme conforme.
- Les boucles proposées sont en réalité des allers-retours sur le même chemin.
- Le générateur favorise les routes parce qu'elles sont plus directes.
- Le menu bloque toute l'appli pendant un téléchargement de zone.

## 3. Approches envisagées

| | Approche | Pour | Contre |
|---|---|---|---|
| **A** | **Tout dans le backend Python** : téléchargement de zone, altitude, graphe, recherche ; front = carte + formulaire | un seul langage ; contrôle complet de la fiabilité ; réutilise le module GPX ; les séances appelleront le même service | pas de génération sur mobile en lecture seule ; ajoute `numpy` (et Pillow en dépendance principale) |
| B | Service de routage en ligne (OpenRouteService, GraphHopper, BRouter) | très rapide à brancher, n'importe où | boucles automatiques faites d'allers-retours, pas d'objectif de D+, quotas, peu de prise sur les chemins privés |
| C | Comme Foulée : préparation en Python, recherche en JavaScript dans le navigateur | génération possible sur mobile plus tard | logique coupée entre deux langages, contrôle plus dur à partager, sans bénéfice puisque l'appli a déjà un backend local |

**Choix : A** (choix de l'utilisateur). C'est l'approche qui donne le plus de prise sur la fiabilité
et qui prépare directement l'appel depuis une séance.

## 4. Décisions prises avec l'utilisateur

| Sujet | Décision |
|---|---|
| Première version | Générateur autonome, pour vérifier rapidement les GPX ; lien aux séances plus tard |
| Priorité | Fiabilité des tracés (les 3 défauts de la section 1) |
| Couverture | N'importe où, zones téléchargées selon les besoins du moment |
| Chemins | Privilégier au maximum les chemins sans voiture |
| Architecture | Approche A |
| Liberté vis-à-vis de l'artefact | Améliorations bienvenues (vraie carte, etc.) |

## 5. Vue d'ensemble

```
 Front (Svelte)                       Backend (Python, FastAPI)
 ┌──────────────────────┐            ┌────────────────────────────────────────────┐
 │ Menu « Parcours »     │  POST      │ coach/routes/ (nouveau paquet)             │
 │  - carte Leaflet      │──────────▶ │  zone.py      téléchargement + cache zone  │
 │  - formulaire         │  job id    │  osm.py       requête Overpass, filtrage   │
 │  - propositions +     │ ◀───────── │  elevation.py tuiles Tilezen, lissage      │
 │    fiche de contrôle  │  GET état  │  graph.py     graphe des tronçons          │
 │  - profil, GPX        │ ◀───────── │  search.py    A*, boucles, A→B             │
 └──────────────────────┘            │  check.py     contrôle de fiabilité        │
                                      │  gpx_out.py   écriture GPX                 │
                                      │ coach/services/routes.py  generate_routes  │
                                      └────────────────────────────────────────────┘
        ▲ tuiles de carte OSM                    ▲ Overpass API     ▲ tuiles Tilezen (S3)
```

Le nom de paquet `coach/routes/` est indicatif (il y a déjà « route » au sens page du front) ;
`coach/courses/` ou `coach/parcours/` conviennent aussi : au constructeur de trancher.

## 6. Conception détaillée

### 6.1 La zone

- **Emprise** : un carré centré sur le départ (ou englobant départ et arrivée pour un A→B, plus une
  marge de 2 km). Côté du carré dérivé de la distance demandée : pour une boucle, ≈ distance / 2,
  borné entre 6 km et 30 km. La distance d'une boucle est limitée à **3–60 km** ; un A→B est limité
  à 60 km à vol d'oiseau × 1,5.
- **Mosaïque de carreaux** : l'emprise est couverte par des **carreaux fixes de 0,1° × 0,1°**
  (≈ 8 × 11 km). Chaque carreau est téléchargé (Overpass + tuiles d'altitude) et mis en cache
  séparément ; le graphe de la demande est assemblé à partir des carreaux, en recollant les ways par
  leurs id de nœuds OSM (un way à cheval sur deux carreaux apparaît dans les deux réponses : on
  dédoublonne par id). Ainsi une grande zone urbaine se télécharge en plusieurs petites requêtes,
  et une demande voisine réutilise les carreaux déjà là.
- **Cache** : `data_dir()/parcours/carreaux/<lat>_<lon>/` (données OSM brutes compressées + mosaïque
  d'altitude du carreau). Le graphe assemblé peut aussi être mis en cache par emprise (format au
  choix du constructeur, avec un numéro de version ; un format périmé est reconstruit). Les carreaux
  ne sont **pas** en base (ni locale ni Turso) : c'est un cache de machine, effaçable.
- **Durée de vie** : une zone de plus de 90 jours est retéléchargée à la prochaine demande ; un
  bouton dans le menu vide le cache. Pas de purge automatique sur la taille dans cette version.

### 6.2 Les chemins : OSM brut via Overpass

On part des **données OSM brutes** plutôt que d'Overture, parce qu'Overture simplifie les
étiquettes d'accès dont on a besoin pour exclure les chemins privés.

- Requête Overpass sur l'emprise : `way["highway"]` + nœuds, sortie JSON avec géométrie. Plus les
  polygones de forêt (`landuse=forest`, `natural=wood`) pour la préférence « forêt ».
- **Exclus** du graphe :
  - `highway=motorway|trunk|motorway_link|trunk_link|construction|proposed|raceway|bus_guideway`
  - `access=private|no` sans `foot=yes|designated|permissive`
  - `foot=no`, `foot=private`
  - `area=yes` (places piétonnes en polygone), chemins `abandoned:*`, `disused:*`
  - `highway=steps` gardé mais pénalisé.
- **Classes de coût** (préférence « sans voiture » par défaut) :

  | Classe | Étiquettes | Facteur |
  |---|---|---|
  | sans voiture | `path`, `footway`, `bridleway`, `track`, `pedestrian`, `cycleway`, toute voie avec `motor_vehicle=no` ou `access=no`+`foot=yes` | 1,0 |
  | quasi sans voiture | `living_street`, `service` (hors `service=driveway|parking_aisle`), `track` `tracktype=grade1` | 1,3 |
  | petite route | `residential`, `unclassified` | 2,5 |
  | route | `tertiary` | 5 |
  | grande route | `secondary`, `primary` | 12 |
  | escaliers | `steps` | 1,5 |

  Les facteurs sont des valeurs de départ, à régler sur des tracés réels ; ils vivent dans une
  table unique pour être ajustés sans toucher à l'algorithme.

  **« Sans voiture » décoché** : un second profil, plus doux, mais qui ne favorise jamais les routes
  (sans voiture 1,0 ; quasi sans voiture 1,1 ; petite route 1,3 ; route 2 ; grande route 4 ;
  escaliers 1,5). Les exclusions restent identiques dans les deux profils.
- **Service partagé** : respecter la politique d'usage d'Overpass (un appel par zone, `User-Agent`
  générique de l'appli sans donnée personnelle, délai d'attente long, gestion des réponses 429/504
  avec un message clair). Un serveur de repli (`overpass.kumi.systems` ou similaire) peut être
  essayé automatiquement.

### 6.3 L'altitude : Tilezen + lissage

- Tuiles **Terrarium** sur le S3 public AWS (`https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png`),
  zoom 13 (≈ 9,5 m par pixel), décodées avec Pillow : `alt = R×256 + G + B/256 − 32768`.
- Mosaïque de l'emprise, puis **flou gaussien** sur la grille (σ = 3 pixels, valeur calée par
  l'artefact) codé en `numpy` (noyau séparable), sans scipy.
- Chaque tronçon est échantillonné **tous les 20 m** ; altitude par interpolation bilinéaire dans la
  grille lissée ; D+ et D− calculés **dans chaque sens**.
- Ne **pas** utiliser Copernicus GLO-30 (modèle de surface : il gonfle le D+ en forêt).

### 6.4 Le graphe

- Les ways sont coupés en **tronçons entre carrefours** (nœud partagé par ≥ 2 ways, ou extrémité).
  On garde la plus grande composante connexe **qui contient le point le plus proche du départ**
  (attention : pas forcément la plus grande de la zone).
- Chaque tronçon stocke : longueur, D+ et D− par sens, classe de coût, part en forêt, nom, id OSM,
  géométrie (lat/lon + altitude échantillonnée pour l'export ; géométrie simplifiée ~3 m pour
  l'affichage), `oneway` ignoré pour la course à pied sauf `oneway:foot=yes`.
- Accroche du départ / de l'arrivée : point du graphe le plus proche **sur un tronçon autorisé**,
  à moins de 300 m ; sinon erreur explicite (« aucun chemin praticable près de ce point »).

### 6.5 La recherche

**Coût d'un tronçon** (inspiré de Foulée) :

```
coût = longueur × facteur_classe
       × (préférence forêt : 1,5 si part en forêt < 50 %)
       × terme_relief            # dépend de l'objectif de D+, voir ci-dessous
       × (1 + pénalité_reprise)  # tronçon déjà utilisé dans la boucle en cours
```

`terme_relief` : `max(0,3 ; 1 − k × montée/longueur)` pour chercher du D+, `1 + k × relief/longueur`
pour chercher du plat, et pour une **valeur cible** de D+ le `k` est ajusté par itérations (si le D+
obtenu est trop bas on favorise les montées, trop haut on les pénalise).

**A→B** : A\* entre les deux points accrochés, heuristique = distance à vol d'oiseau × facteur
minimal. Jusqu'à 3 variantes en pénalisant les tronçons déjà proposés (une seule si les autres
recouvrent la première à plus de 70 %). Pas de distance visée dans cette version.

**Cible de D+ et mesure** : la boucle d'ajustement de `k` converge sur le D+ mesuré par
`analyze_gpx` sur la trace candidate (la référence de l'appli, voir 6.6), et non sur les sommes
du graphe : le petit lissage supplémentaire d'`analyze_gpx` donne un D+ légèrement plus bas.

**Boucle** :
1. Tirer 2 ou 3 points de passage autour du départ, sur un cercle de rayon ≈ distance / (2π) × r,
   avec des directions variées (une seule direction de départ par proposition, pour la diversité).
2. Relier départ → P1 → P2 (→ P3) → départ par A\*, en pénalisant fortement les tronçons déjà pris
   dans la boucle (les deux sens).
3. Ajuster r (recherche par dichotomie, quelques itérations) jusqu'à tomber dans la tolérance de
   distance.
4. Recommencer avec d'autres directions ; garder les candidats qui passent le contrôle (6.6) ;
   écarter ceux qui recouvrent à plus de 50 % une proposition déjà retenue.
5. Rendre les **3 à 5 meilleurs**, triés par score (écart à la demande, part sans voiture).

Budget : quelques secondes de calcul sur une zone en cache. Si le budget est épuisé sans 3
propositions conformes, on rend celles qu'on a (même zéro), plus la meilleure proposition hors
tolérance, **marquée comme telle** avec la raison.

### 6.6 Le contrôle de fiabilité

Chaque candidat passe par `check.py`, qui travaille sur la **trace finale** (la suite de points
écrite dans le GPX), pas sur les sommes du graphe, pour attraper les erreurs d'assemblage :

| Règle | Seuil (départ, réglable) | Effet |
|---|---|---|
| Distance (boucle) | ±5 % de la demande | hors tolérance si dépassé |
| D+ (valeur cible) | ±15 %, ou ±30 m si la cible est < 200 m | hors tolérance si dépassé |
| D+ (« plat » ou « max ») | pas de seuil : seule la distance décide de la conformité ; le classement trie par D+ croissant (plat) ou décroissant (max) | classement |
| Part de chemin repris | ≤ 10 % de la distance, hors tronc commun de départ ≤ 500 m (boucle) ; 0 % hors approche des points en A→B | rejet |
| Demi-tour sur place | aucun demi-tour hors d'une extrémité de cul-de-sac « tronc » | rejet |
| Voies interdites | 0 tronçon exclu (6.2) | rejet (bug : ne doit jamais arriver) |
| Part sur route ouverte aux voitures | affichée, pas de seuil | information |

La distance et le D+ de la trace sont recalculés avec le **module GPX existant**
(`coach/analysis/gpx.py`, `analyze_gpx`) sur le GPX généré : c'est ce que l'appli affiche déjà
partout, et c'est le même calcul que pour un GPX de course importé.

**Limite honnête** : ce contrôle vérifie l'assemblage, pas le modèle d'altitude (même source). La
justesse du D+ face au réel se vérifie par un **calage** : une commande de développement
(`coach parcours-calage`, nom au choix) prend quelques activités Garmin de l'athlète (trace GPS
téléchargée via `garminconnect`), recalcule leur D+ avec la chaîne 6.3, et affiche l'écart au D+
Garmin pour σ = 1 / 1,5 / 2 / 3, avec le score de l'artefact (moyenne des |ln(D+ calculé / D+
Garmin)|). Elle n'est pas exposée dans l'UI. Si un autre σ fait mieux que 3 de façon nette, on
retient ce σ (constante unique) ; l'objectif est un écart moyen ≤ 10 %.

### 6.7 Le GPX produit

- Une `trk` unique, un point tous les ~20 m avec `<ele>` (altitude lissée), nom de la trace
  (« Boucle 12,3 km · D+ 240 m »), et la mention « © contributeurs OpenStreetMap » dans `metadata`.
- Pas d'horodatage (pas une activité).
- Doit être relu sans erreur par `analyze_gpx` (testé).

### 6.8 Le service et l'API

```python
class RouteRequest(BaseModel):
    kind: Literal["loop", "a_to_b"]
    start: LatLon
    end: LatLon | None            # requis pour a_to_b
    distance_km: float | None     # boucle : 3–60, requis ; a_to_b : ignoré dans cette version
    elevation: ElevationGoal      # {"mode": "target", "d_plus_m": 300} | {"mode": "flat"} | {"mode": "max"}
    terrain: TerrainPrefs         # car_free: bool = True, forest: bool = False
    count: int = 5

class RouteProposal(BaseModel):
    id: str
    distance_km: float
    d_plus_m: int
    d_minus_m: int
    car_free_share: float         # 0–1
    reused_share: float
    forest_share: float
    conforming: bool
    issues: list[str]             # « D+ 380 m pour 300 demandés (+27 %) »
    geometry: list[LatLon]        # simplifiée, pour la carte
    profile: list[ProfilePoint]   # réutilise le modèle de coach/analysis/gpx.py

def generate_routes(request: RouteRequest, *, progress=None) -> RouteResult
```

Le service ne connaît ni HTTP ni Svelte : une future séance construira un `RouteRequest` à partir
de ses caractéristiques.

**Routes HTTP** (préfixe `/api/parcours`, protégées par le PIN comme les autres) :
- `POST /api/parcours/jobs` → lance la génération dans un thread (zone à télécharger possible),
  renvoie un id. Un seul job à la fois ; un nouveau job annule le précédent.
- `GET /api/parcours/jobs/{id}` → état (`zone` / `graphe` / `recherche` / `terminé` / `erreur`),
  progression, puis résultat. Le front interroge toutes les ~1 s.
- `GET /api/parcours/jobs/{id}/proposals/{pid}.gpx` → fichier GPX (gardé en mémoire avec le
  résultat du dernier job).
- `DELETE /api/parcours/cache` → vide le cache des zones.
- `GET /api/parcours/geocode?q=` → recherche d'un lieu (Nominatim, voir 6.9), relayée par le
  backend pour contrôler le `User-Agent` et le débit.

Le modèle de thread unique s'inspire de `HistoryRunner` (`coach/services/history.py`).

### 6.9 Le front : menu « Parcours »

- Nouvelle entrée « Parcours » dans la barre latérale (icône carte), absente en lecture seule
  (`READONLY`), visible même sans objectif ni Garmin connecté.
- **Carte** : Leaflet (plus léger que MapLibre, suffisant pour des tuiles raster) avec fond
  OpenStreetMap standard ; mention « © contributeurs OpenStreetMap ». Leaflet est chargé seulement
  sur cette page (import dynamique) pour ne pas alourdir le reste.
- **Départ** : clic sur la carte, bouton « Ma position » (géolocalisation du navigateur), ou
  recherche d'un lieu. Arrivée de la même façon pour un A→B. Le dernier départ est mémorisé
  (`localStorage`).
- **Formulaire** : type (Boucle / A→B), distance, objectif de D+ (Plat / Cible en m / Max),
  « Sans voiture » coché par défaut, « Forêt de préférence ».
- **Pendant le calcul** : étape en cours (« Téléchargement de la zone… », « Construction du
  graphe… », « Recherche des boucles… »), le reste de l'appli reste utilisable.
- **Résultats** : liste de cartes à gauche (ou au-dessus sur mobile), une par proposition, avec la
  fiche de contrôle et le badge ; la proposition sélectionnée est tracée sur la carte (bornes km,
  flèche de sens), les autres en gris ; profil d'altitude en dessous (réutiliser
  `components/race/ElevationProfile.svelte` si son interface le permet) ; bouton « Télécharger le
  GPX ».

```
┌ Parcours ─────────────────────────────────────────────────────────┐
│ [Boucle|A→B]  Départ: Bois de Vincennes ▾  12 km  D+ [Cible] 150 m │
│ [x] Sans voiture  [ ] Forêt de préférence            [Générer]    │
├──────────────────────┬────────────────────────────────────────────┤
│ ● 1  12,2 km · 158 m │                                            │
│   ✓ conforme         │              (carte Leaflet,               │
│   sans voiture 92 %  │               tracé sélectionné)           │
│   repris 3 %         │                                            │
│ ○ 2  11,8 km · 142 m │                                            │
│ ○ 3  12,6 km · 171 m │                                            │
│   ⚠ D+ +14 %         ├────────────────────────────────────────────┤
│ [Télécharger GPX]    │   profil d'altitude                         │
└──────────────────────┴────────────────────────────────────────────┘
```

### 6.10 Dépendances et packaging

- Ajouter `numpy` et `pillow` aux dépendances principales (`pillow` n'est aujourd'hui que dans le
  groupe `desktop`). Pas de scipy, pyarrow, rasterio ni shapely.
- `httpx` (déjà présent) pour Overpass, Tilezen et Nominatim.
- Vérifier que l'installateur PyInstaller embarque numpy (hook standard) ; mesurer la taille ajoutée.
- Front : `leaflet` dans `web/package.json`.

### 6.11 Erreurs

Messages en français, sans jargon : Overpass indisponible ou saturé (« Le service de cartes est
saturé, réessaie dans une minute »), pas d'Internet, départ loin de tout chemin, zone sans
proposition conforme (« Aucune boucle de 12 km sans voiture ici ; essaie 10 km ou décoche Sans
voiture »). Ajouter les classes d'erreur au mécanisme d'erreurs existant de l'API
(`CoachError` / gestionnaires dans `coach/api/app.py`).

## 7. Tests

- **Unitaires, sans réseau** : décodage Terrarium, flou gaussien, échantillonnage et D+ par sens,
  filtrage des étiquettes OSM (cas privés/foot=no), découpage en tronçons, A\*, boucle sur un petit
  graphe synthétique (grille avec une route et des sentiers : la boucle doit choisir les sentiers),
  contrôle (cas aller-retour rejeté, cas hors tolérance marqué), GPX relu par `analyze_gpx`.
- **Intégration, sans réseau** : une petite zone réelle figée en fixture (réponse Overpass JSON +
  quelques tuiles PNG) → `generate_routes` de bout en bout ; propositions conformes, aucune voie
  exclue.
- **`live`** (exclus par défaut, comme les tests Garmin/Claude) : une vraie zone téléchargée.
- **Front** (vitest) : formulaire, affichage des badges, carte remplacée par un bouchon comme
  `EChartStub`.

## 8. Choix faits par Claude pendant la relecture (à vérifier par l'utilisateur)

- A→B sans distance visée dans cette version (1 à 3 variantes).
- La référence de D+ est celle de l'appli (`analyze_gpx`) ; calage visé ≤ 10 % d'écart au D+ Garmin.
- « Plat » et « Max » : la conformité ne porte que sur la distance, le D+ sert au classement.
- Téléchargement en carreaux de 0,1° recollés, pour tenir les grandes zones urbaines.
- « Sans voiture » décoché : profil plus doux, qui ne favorise jamais les routes.

## 9. Laissé au constructeur

- Nom du paquet Python et format de sérialisation du graphe.
- Valeurs exactes du rayon des boucles, du nombre de points de passage, des itérations, de la
  pénalité de reprise : à régler sur des cas réels, dans une table de constantes.
- Structure de données du graphe (listes d'adjacence `numpy` ou dictionnaires) tant que la
  génération reste en quelques secondes sur une zone de 30 × 30 km.
- Découpage en plusieurs PR (suggestion : zone + altitude + graphe ; recherche + contrôle ; API ;
  front).

## 10. Plus tard (hors de cette version)

- Appel depuis une séance du plan (sortie longue → boucle avec D+ ; côtes → recherche de montées ;
  seuil → portion plate et roulante), dans l'esprit de Foulée.
- Pétales, mémoire des tracés déjà proposés, envoi sur la montre comme parcours Garmin.
- Calage σ dans l'UI, purge du cache par taille.
