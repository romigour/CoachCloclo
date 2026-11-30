# Générateur de parcours — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un menu « Parcours » qui génère, n'importe où, des boucles et des A→B fiables (chemins
ouverts aux piétons, sans voiture de préférence, distance et D+ contrôlés) et les exporte en GPX.

**Architecture:** Tout dans le backend Python : un paquet `coach/parcours/` (carreaux OSM via
Overpass + altitude Tilezen mis en cache, graphe des tronçons, A\*, boucles, contrôle de
fiabilité, GPX) derrière un service `generate_routes` et une tâche de fond unique exposée par
`/api/parcours`. Le front Svelte ajoute une page avec carte Leaflet, formulaire et fiches de
contrôle.

**Tech Stack:** Python 3.12, FastAPI, pydantic 2, httpx, numpy, Pillow, gpxpy ; Svelte 5, Vite,
vitest, Leaflet, ECharts (profil existant).

**Spec:** `docs/superpowers/specs/2026-11-30-generateur-parcours-design.md` (à lire avant toute tâche).

## Global Constraints

- Paquet Python : `coach/parcours/` ; service : `coach/services/parcours.py` ; routes HTTP sous `/api/parcours`.
- Dépendances ajoutées : `numpy`, `pillow` (dépendances principales) ; front : `leaflet` + `@types/leaflet`. Interdits : scipy, pyarrow, rasterio, shapely, networkx.
- Altitude : tuiles Terrarium `https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png`, zoom 13, `alt = R×256 + G + B/256 − 32768`, flou gaussien σ = 3 pixels, échantillonnage tous les 20 m, interpolation bilinéaire. Jamais Copernicus.
- Chemins : OSM brut via Overpass (`https://overpass-api.de/api/interpreter`, repli `https://overpass.kumi.systems/api/interpreter`).
- Carreaux fixes de 0,1° × 0,1° ; cache sous `data_dir()/parcours/` ; carreau OSM périmé après 90 jours ; jamais en base.
- Boucle : distance 3–60 km ; côté de l'emprise ≈ distance / 2, borné à [6 km, 30 km]. A→B : sans distance visée, distance à vol d'oiseau × 1,5 ≤ 60 km, marge d'emprise 2 km.
- Accroche du départ / de l'arrivée : ≤ 300 m d'un tronçon autorisé, sinon erreur « Aucun chemin praticable près de ce point ».
- Tolérances : distance (boucle) ±5 % ; D+ cible ±15 %, ou ±30 m si cible < 200 m ; chemin repris ≤ 10 % hors tronc de départ ≤ 500 m (boucle), 0 % en A→B ; aucun demi-tour hors cul-de-sac.
- 3 à 5 propositions pour une boucle (`count` par défaut 5), 1 à 3 pour un A→B ; doublon si recouvrement > 50 % (boucle) / > 70 % (A→B).
- Tous les textes visibles en français ; mention « © contributeurs OpenStreetMap » sur la carte et dans le `<metadata>` du GPX.
- `User-Agent` des appels sortants : `CoachCloclo/<app_version()>` — aucune donnée personnelle.
- Le menu n'existe pas en lecture seule (`READONLY`).

## Review Focus

1. **Départ loin de tout chemin** (mer, champ, autoroute) : message clair dans l'état du job, pas de trace d'erreur. → test `test_snap_too_far` (tâche 5) et `test_job_error_message` (tâche 8).
2. **Overpass saturé (429/504), délai dépassé ou pas d'Internet** : repli sur le second serveur, puis message « Le service de cartes est saturé, réessaie dans une minute » ; les carreaux déjà en cache ne sont pas retéléchargés. → `test_overpass_fallback_then_error` et `test_only_missing_tiles_downloaded` (tâche 4).
3. **Chemin à cheval sur deux carreaux** : le graphe doit rester d'un seul tenant (ways dédoublonnés par id, nœuds partagés). → `test_way_across_tiles_is_stitched` (tâche 4) + `test_graph_connected_across_tiles` (tâche 5).
4. **Aucune boucle conforme** (centre-ville dense, distance impossible) : on rend la meilleure, marquée « hors tolérance » avec la raison, jamais une liste vide silencieuse ni une boucle non conforme présentée conforme. → `test_loop_no_conforming_returns_flagged_best` (tâche 7).
5. **Nouveau job pendant un job en cours / rechargement de la page** : l'ancien est annulé, l'état du dernier job reste lisible, un id inconnu renvoie 404. → `test_new_job_cancels_previous` (tâche 8) et `test_unknown_job_404` (tâche 9).

---

## Structure des fichiers

| Fichier | Rôle |
|---|---|
| `coach/parcours/__init__.py` | docstring du paquet |
| `coach/parcours/models.py` | modèles pydantic publics (requête, proposition, résultat), erreurs |
| `coach/parcours/geo.py` | distances, projection locale, échantillonnage d'une polyligne |
| `coach/parcours/elevation.py` | tuiles Terrarium, mosaïque, flou, échantillonneur |
| `coach/parcours/osm.py` | requête Overpass, classification des étiquettes, profils de coût, forêts |
| `coach/parcours/zone.py` | carreaux, emprise, cache disque, téléchargeur HTTP |
| `coach/parcours/graph.py` | graphe des tronçons, composante, accroche |
| `coach/parcours/trace.py` | trace d'un chemin du graphe, écriture GPX, contrôle de fiabilité |
| `coach/parcours/search.py` | coût, A\*, A→B, boucles, classement |
| `coach/services/parcours.py` | `generate_routes`, `ParcoursRunner` (tâche de fond) |
| `coach/api/app.py` | routes `/api/parcours/*` |
| `coach/cli.py` | commande `parcours-calage` |
| `web/src/routes/Parcours.svelte` + `web/src/components/parcours/*` | page, carte, formulaire, fiches |

Tests miroirs sous `tests/parcours/`, `tests/services/test_parcours.py`, `tests/api/test_parcours_api.py`, `web/src/routes/Parcours.test.ts`.

---

### Tâche 1 : modèles, géométrie et dépendances

**Files:**
- Modify: `pyproject.toml` (ajouter `numpy`, `pillow` aux `dependencies`), `uv.lock` (`uv lock`)
- Create: `coach/parcours/__init__.py`, `coach/parcours/models.py`, `coach/parcours/geo.py`
- Test: `tests/parcours/__init__.py`, `tests/parcours/test_models.py`, `tests/parcours/test_geo.py`

**Interfaces:**
- Produces (`models.py`) :
  - `LatLon(BaseModel)`: `lat: float` (−90..90), `lon: float` (−180..180)
  - `ElevationGoal(BaseModel)`: `mode: Literal["target","flat","max"]`, `d_plus_m: int | None = None` (requis et ≥ 0 si `target`)
  - `TerrainPrefs(BaseModel)`: `car_free: bool = True`, `forest: bool = False`
  - `RouteRequest(BaseModel)`: `kind: Literal["loop","a_to_b"]`, `start: LatLon`, `end: LatLon | None = None`, `distance_km: float | None = None`, `elevation: ElevationGoal = ElevationGoal(mode="flat")`, `terrain: TerrainPrefs = TerrainPrefs()`, `count: int = 5` (1..5)
  - `RouteProposal(BaseModel)`: `id: str`, `distance_km: float`, `d_plus_m: int`, `d_minus_m: int`, `car_free_share: float`, `reused_share: float`, `forest_share: float`, `conforming: bool`, `issues: list[str]`, `geometry: list[tuple[float, float]]` (lat, lon), `profile: list[ProfilePoint]` (de `coach.analysis.gpx`)
  - `RouteResult(BaseModel)`: `proposals: list[RouteProposal]`, `message: str | None = None`
  - `class ParcoursError(CoachError)` (message utilisateur) ; `class ZoneUnavailable(ParcoursError)` (réseau / service externe)
- Produces (`geo.py`) : `haversine_m(a: tuple[float,float], b: tuple[float,float]) -> float` ; `class LocalProjection(origin: tuple[float,float])` avec `to_xy(lat, lon) -> tuple[float,float]` (mètres, équirectangulaire) et `to_latlon(x, y)` ; `resample(points: list[tuple[float,float]], step_m: float = 20) -> list[tuple[float,float]]` (garde le premier et le dernier point).

- [ ] **Step 1: Write the failing tests**

```python
# tests/parcours/test_models.py
def test_loop_requires_distance_in_range():
    with pytest.raises(ValidationError): RouteRequest(kind="loop", start=P, distance_km=None)
    with pytest.raises(ValidationError): RouteRequest(kind="loop", start=P, distance_km=2.9)
    with pytest.raises(ValidationError): RouteRequest(kind="loop", start=P, distance_km=60.1)
    assert RouteRequest(kind="loop", start=P, distance_km=12).count == 5

def test_a_to_b_requires_end_and_limits_span():
    with pytest.raises(ValidationError): RouteRequest(kind="a_to_b", start=P)
    far = LatLon(lat=P.lat + 0.5, lon=P.lon)          # ≈ 55 km → × 1,5 > 60
    with pytest.raises(ValidationError): RouteRequest(kind="a_to_b", start=P, end=far)

def test_target_elevation_requires_value():
    with pytest.raises(ValidationError): ElevationGoal(mode="target")
    assert ElevationGoal(mode="target", d_plus_m=300).d_plus_m == 300

def test_parcours_error_is_coach_error():
    assert issubclass(ZoneUnavailable, CoachError)
```

```python
# tests/parcours/test_geo.py
def test_haversine_one_degree_latitude():
    assert haversine_m((45, 2), (46, 2)) == pytest.approx(111_195, rel=1e-3)

def test_projection_round_trip():
    p = LocalProjection((45.0, 2.0)); x, y = p.to_xy(45.01, 2.01)
    assert p.to_latlon(x, y) == pytest.approx((45.01, 2.01), abs=1e-7)

def test_resample_every_20m_keeps_ends():
    line = [(45.0, 2.0), (45.0 + 100 / 111_195, 2.0)]   # 100 m
    pts = resample(line, 20)
    assert len(pts) == 6 and pts[0] == line[0] and pts[-1] == pytest.approx(line[-1])
```

- [ ] **Step 2: Run** `uv run pytest tests/parcours -q` → FAIL (`ModuleNotFoundError: coach.parcours`).
- [ ] **Step 3: Implement** les modèles (validations par `model_validator`, message français) et `geo.py` ; ajouter `numpy` et `pillow` à `pyproject.toml`, puis `uv lock`.
- [ ] **Step 4: Run** `uv run pytest tests/parcours -q` → PASS.
- [ ] **Step 5: Commit** `feat(parcours): modèles de requête et outils géométriques`.

---

### Tâche 2 : altitude (Terrarium, mosaïque, flou, échantillonnage)

**Files:**
- Create: `coach/parcours/elevation.py`
- Test: `tests/parcours/test_elevation.py`

**Interfaces:**
- Consumes: rien des autres tâches (le téléchargement est injecté).
- Produces:
  - `ZOOM = 13`, `SIGMA_PX = 3.0`
  - `tile_xy(lat: float, lon: float, z: int = ZOOM) -> tuple[int, int]`
  - `tiles_for_bbox(south, west, north, east, z=ZOOM) -> list[tuple[int, int]]`
  - `decode_terrarium(png: bytes) -> np.ndarray` (256×256 float32)
  - `gaussian_blur(grid: np.ndarray, sigma: float) -> np.ndarray` (noyau séparable, rayon `ceil(3σ)`, bords en `reflect`)
  - `class ElevationGrid` : construit par `ElevationGrid.from_tiles(tiles: dict[tuple[int,int], np.ndarray], z=ZOOM, sigma=SIGMA_PX)` (mosaïque puis flou) ; méthode `sample(lat: float, lon: float) -> float` (bilinéaire en coordonnées pixel Web Mercator) ; `covers(lat, lon) -> bool`.

- [ ] **Step 1: Write the failing tests**

```python
def test_decode_terrarium_formula():
    png = _png_rgb((128, 100, 128))          # 128*256 + 100 + 0.5 − 32768 = 100.5
    assert decode_terrarium(png)[0, 0] == pytest.approx(100.5)

def test_tile_xy_known_value():
    assert tile_xy(48.8566, 2.3522) == (4149, 2818)   # Paris, z13

def test_blur_keeps_constant_and_reduces_noise():
    flat = np.full((64, 64), 200.0); assert gaussian_blur(flat, 3) == pytest.approx(flat)
    noisy = flat + np.random.default_rng(0).normal(0, 5, flat.shape)
    assert gaussian_blur(noisy, 3).std() < noisy.std() / 3

def test_sample_bilinear_on_ramp_across_two_tiles():
    # deux tuiles voisines formant une rampe est-ouest de 0 à 511 m ; σ = 0 pour tester l'interpolation
    grid = ElevationGrid.from_tiles({(x0, y0): ramp_left, (x0 + 1, y0): ramp_right}, sigma=0)
    lat, lon = _pixel_center_latlon(x0, y0, px=255.5, py=10)
    assert grid.sample(lat, lon) == pytest.approx(255.5, abs=0.01)

def test_covers_false_outside_mosaic(): ...   # point hors des tuiles → False ; sample lève ValueError
```

- [ ] **Step 2: Run** `uv run pytest tests/parcours/test_elevation.py -q` → FAIL.
- [ ] **Step 3: Implement** avec Pillow (`Image.open(BytesIO(png)).convert("RGB")`) et numpy ; Web Mercator : `x = (lon+180)/360·2^z`, `y = (1 − asinh(tan φ)/π)/2·2^z`, pixel = fraction × 256.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(parcours): altitude Terrarium lissée`.

---

### Tâche 3 : OSM (requête, classification, profils de coût, forêts)

**Files:**
- Create: `coach/parcours/osm.py`
- Test: `tests/parcours/test_osm.py`

**Interfaces:**
- Produces:
  - `CostClass = Literal["car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"]`
  - `PROFILES: dict[Literal["car_free","soft"], dict[CostClass, float]]` — valeurs exactes du spec 6.2 :
    `car_free`: 1.0 / 1.3 / 2.5 / 5 / 12 / 1.5 ; `soft`: 1.0 / 1.1 / 1.3 / 2 / 4 / 1.5 (ordre : car_free, quasi_car_free, small_road, road, major_road, steps).
  - `classify(tags: dict[str, str]) -> CostClass | None` (None = exclu)
  - `overpass_query(south, west, north, east) -> str` (ways `highway` avec `out geom` + nœuds id via `out body geom`, plus `landuse=forest` / `natural=wood` ways et relations, `[out:json][timeout:90]`)
  - `@dataclass OsmWay: id: int, nodes: list[int], coords: list[tuple[float,float]], tags: dict[str,str]`
  - `@dataclass OsmData: ways: list[OsmWay], forests: list[list[tuple[float,float]]]` (anneaux extérieurs)
  - `parse_overpass(payload: dict) -> OsmData` (ne garde que les ways dont `classify` ≠ None ; forêts : ways fermés et anneaux `outer` des relations)
  - `class ForestIndex(polygons)` avec `contains(lat, lon) -> bool` (rayon pair-impair, préfiltre par boîte englobante).

Règles de `classify` (spec 6.2) : exclus `motorway|trunk|motorway_link|trunk_link|construction|proposed|raceway|bus_guideway`, `area=yes`, clés `abandoned:highway`/`disused:highway` (et `highway=abandoned|disused`), `foot=no|private`, `access=private|no` sauf si `foot=yes|designated|permissive`. `service=driveway|parking_aisle` → `small_road` ; autres `service`, `living_street`, `track`+`tracktype=grade1` → `quasi_car_free` ; `path|footway|bridleway|track|pedestrian|cycleway`, ou toute voie avec `motor_vehicle=no`, ou `access=no`+`foot=yes` → `car_free` ; `residential|unclassified` → `small_road` ; `tertiary(_link)` → `road` ; `secondary|primary(_link)` → `major_road` ; `steps` → `steps` ; autre valeur de `highway` → exclu.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("tags,expected", [
    ({"highway": "path"}, "car_free"),
    ({"highway": "track", "tracktype": "grade1"}, "quasi_car_free"),
    ({"highway": "residential"}, "small_road"),
    ({"highway": "residential", "motor_vehicle": "no"}, "car_free"),
    ({"highway": "service", "service": "driveway"}, "small_road"),
    ({"highway": "tertiary"}, "road"),
    ({"highway": "primary"}, "major_road"),
    ({"highway": "steps"}, "steps"),
    ({"highway": "motorway"}, None),
    ({"highway": "track", "access": "private"}, None),
    ({"highway": "track", "access": "private", "foot": "yes"}, "car_free"),
    ({"highway": "footway", "foot": "no"}, None),
    ({"highway": "pedestrian", "area": "yes"}, None),
    ({"highway": "abandoned"}, None),
    ({"highway": "bus_stop"}, None),
])
def test_classify(tags, expected): assert classify(tags) == expected

def test_profiles_never_favour_roads():
    for p in PROFILES.values():
        assert p["car_free"] <= p["quasi_car_free"] <= p["small_road"] <= p["road"] <= p["major_road"]

def test_parse_overpass_filters_and_collects_forests(): ...  # fixture dict : 1 path, 1 motorway, 1 forêt (way) , 1 multipolygone → 1 way, 2 anneaux
def test_forest_index_contains(): ...                       # carré : centre True, dehors False
```

- [ ] **Step 2: Run** `uv run pytest tests/parcours/test_osm.py -q` → FAIL.
- [ ] **Step 3: Implement** `osm.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(parcours): classification OSM et profils sans voiture`.

---

### Tâche 4 : zone (carreaux, emprise, cache, téléchargement)

**Files:**
- Create: `coach/parcours/zone.py`
- Test: `tests/parcours/test_zone.py`

**Interfaces:**
- Consumes: `overpass_query`, `parse_overpass`, `OsmData` (tâche 3) ; `tiles_for_bbox`, `decode_terrarium`, `ElevationGrid` (tâche 2) ; `RouteRequest`, `ZoneUnavailable` (tâche 1).
- Produces:
  - `TILE_DEG = 0.1`, `OSM_MAX_AGE = timedelta(days=90)`
  - `request_bbox(req: RouteRequest) -> tuple[float,float,float,float]` (sud, ouest, nord, est)
  - `carreaux(bbox) -> list[tuple[int,int]]` (indices `floor(lat/0.1)`, `floor(lon/0.1)`)
  - `class Downloader(Protocol)`: `overpass(query: str) -> dict` ; `elevation_tile(z: int, x: int, y: int) -> bytes`
  - `class HttpDownloader` (httpx, `User-Agent: CoachCloclo/<version>`, délai 120 s pour Overpass / 30 s pour les tuiles ; essaie le serveur principal puis le repli sur 429, 5xx ou délai ; lève `ZoneUnavailable("Le service de cartes est saturé, réessaie dans une minute")` ou `ZoneUnavailable("Pas de connexion Internet : impossible de télécharger la zone")`)
  - `class ZoneStore(root: Path, downloader: Downloader, now: Callable[[], datetime] = …)` :
    - `load(bbox, progress: Callable[[str], None] | None = None, cancelled: Callable[[], bool] = lambda: False) -> tuple[OsmData, ElevationGrid]` : télécharge seulement les carreaux OSM manquants ou de plus de 90 jours (`osm/<i>_<j>.json.gz` avec `fetched_at`), les tuiles d'altitude manquantes (`elevation/13/<x>/<y>.png`, jamais périmées), fusionne les ways par id, construit la grille sur l'emprise + 1 tuile de marge ;
    - `clear() -> None` (vide `root`).
  - `default_store() -> ZoneStore` (racine `data_dir()/"parcours"`, `HttpDownloader()`).

Emprise : boucle → carré de côté `clamp(distance_km/2, 6, 30)` km centré sur le départ ; A→B → boîte englobant départ et arrivée + 2 km.

- [ ] **Step 1: Write the failing tests** (avec un `FakeDownloader` qui compte les appels et sert des réponses figées)

```python
def test_request_bbox_loop_side_is_clamped():
    assert _side_km(request_bbox(loop(4))) == pytest.approx(6, rel=0.02)
    assert _side_km(request_bbox(loop(24))) == pytest.approx(12, rel=0.02)
    assert _side_km(request_bbox(loop(60))) == pytest.approx(30, rel=0.02)

def test_carreaux_cover_bbox(): assert carreaux((45.05, 1.95, 45.15, 2.05)) == [(450, 19), (450, 20), (451, 19), (451, 20)]

def test_only_missing_tiles_downloaded(tmp_path):
    store = ZoneStore(tmp_path, fake); store.load(BBOX); n = fake.overpass_calls
    store.load(BBOX); assert fake.overpass_calls == n            # tout en cache

def test_osm_tile_refreshed_after_90_days(tmp_path): ...         # now() + 91 j → un appel de plus

def test_way_across_tiles_is_stitched(tmp_path):
    # même way id renvoyé par deux carreaux → une seule occurrence dans OsmData.ways
    osm, _ = ZoneStore(tmp_path, fake_two_tiles).load(BBOX_TWO_TILES)
    assert [w.id for w in osm.ways].count(42) == 1

def test_overpass_fallback_then_error(httpx_mock_or_transport):
    # principal 429 puis repli OK → données ; principal 504 + repli 504 → ZoneUnavailable avec le message exact
    ...

def test_cancelled_stops_download(tmp_path): ...                 # cancelled() vrai après le 1er carreau → JobCancelled, pas d'autre appel
def test_clear_empties_cache(tmp_path): ...
```

Annulation : `load` lève `JobCancelled` (exception interne définie dans `zone.py`, non `CoachError`) dès que `cancelled()` est vrai entre deux téléchargements.

- [ ] **Step 2: Run** `uv run pytest tests/parcours/test_zone.py -q` → FAIL.
- [ ] **Step 3: Implement** `zone.py` (tests HTTP avec `httpx.MockTransport` injecté dans `HttpDownloader(transport=…)`).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(parcours): carreaux OSM et altitude en cache`.

---

### Tâche 5 : graphe des tronçons

**Files:**
- Create: `coach/parcours/graph.py`
- Test: `tests/parcours/test_graph.py`, `tests/parcours/factories.py` (constructeurs de petits `OsmData` synthétiques en grille et `FlatGrid`/`RampGrid` qui imitent `ElevationGrid.sample`)

**Interfaces:**
- Consumes: `OsmData`, `classify`, `ForestIndex`, `CostClass` (tâche 3) ; `ElevationGrid.sample` (tâche 2, tout objet avec `sample(lat, lon) -> float`) ; `resample`, `haversine_m` (tâche 1) ; `ParcoursError`.
- Produces:
  - `SAMPLE_STEP_M = 20`, `SNAP_MAX_M = 300`
  - `@dataclass Edge: id: int, u: int, v: int, length_m: float, up_m: float, down_m: float` (sens u→v ; le sens v→u a `up=down_m`, `down=up_m`), `cls: CostClass`, `forest_share: float`, `name: str | None`, `way_id: int`, `points: list[tuple[float,float,float]]` (lat, lon, alt, tous les 20 m, de u vers v)
  - `class Graph`: `nodes: dict[int, tuple[float,float]]`, `edges: list[Edge]`, `adj: dict[int, list[tuple[int, bool]]]` (id d'arête, `True` = sens u→v), `degree(node) -> int`, `edge_up(edge_id, forward) -> float`, `edge_down(edge_id, forward) -> float`
  - `build_graph(osm: OsmData, elevation, forests: ForestIndex | None = None) -> Graph` (coupe aux nœuds partagés par ≥ 2 ways et aux extrémités ; `oneway` ignoré sauf `oneway:foot=yes` → une seule direction dans `adj`)
  - `component_with(graph: Graph, node: int) -> Graph` (sous-graphe connexe contenant `node`)
  - `snap(graph: Graph, point: tuple[float,float]) -> int` : nœud d'accroche ; si le point le plus proche est au milieu d'une arête, la scinde en deux et insère un nœud ; lève `ParcoursError("Aucun chemin praticable près de ce point")` au-delà de 300 m.

- [ ] **Step 1: Write the failing tests**

```python
def test_ways_split_at_shared_nodes():
    g = build_graph(cross_osm(), FlatGrid(100))    # deux ways qui se croisent au milieu
    assert len(g.edges) == 4 and g.degree(CENTER) == 4

def test_up_down_per_direction_on_ramp():
    g = build_graph(straight_osm(length_m=1000), RampGrid(slope=0.05))   # +50 m vers l'est
    e = g.edges[0]
    assert g.edge_up(e.id, True) == pytest.approx(50, abs=1) and g.edge_up(e.id, False) == pytest.approx(0, abs=1)

def test_points_every_20m(): ...                    # 1000 m → 51 points, altitudes renseignées

def test_oneway_foot_respected(): ...               # oneway:foot=yes → adj du nœud final ne contient pas le retour

def test_component_with_start_not_largest():
    g = build_graph(two_islands_osm(small_has_start=True), FlatGrid(0))
    assert set(component_with(g, START).nodes) == SMALL_ISLAND_NODES

def test_snap_inserts_node_mid_edge(): ...          # point à 10 m du milieu d'une arête de 200 m → 2 arêtes de 100 m

def test_snap_too_far():
    with pytest.raises(ParcoursError, match="Aucun chemin praticable"): snap(g, far_point_400m)

def test_graph_connected_across_tiles(): ...        # OsmData fusionné (tâche 4) d'un way coupé en deux carreaux → une seule composante
def test_forest_share(): ...                        # moitié d'une arête dans un polygone forêt → 0,5 ± 0,05
```

- [ ] **Step 2: Run** `uv run pytest tests/parcours/test_graph.py -q` → FAIL.
- [ ] **Step 3: Implement** `graph.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(parcours): graphe des tronçons avec D+ par sens`.

---

### Tâche 6 : trace, GPX et contrôle de fiabilité

**Files:**
- Create: `coach/parcours/trace.py`
- Test: `tests/parcours/test_trace.py`

**Interfaces:**
- Consumes: `Graph`, `Edge` (tâche 5) ; `analyze_gpx`, `profile` (`coach/analysis/gpx.py`) ; `RouteRequest`, `RouteProposal` (tâche 1).
- Produces:
  - `Step = tuple[int, bool]` (id d'arête, sens) ; un chemin = `list[Step]`
  - `points_of(graph, path: list[Step]) -> list[tuple[float,float,float]]` (sans doublon aux jonctions)
  - `to_gpx(points, name: str) -> str` (une `trk`, `<ele>` à 0,1 m, pas de `<time>`, `<metadata><desc>© contributeurs OpenStreetMap</desc>`)
  - `@dataclass Check: distance_km: float, d_plus_m: int, d_minus_m: int, reused_share: float, car_free_share: float, forest_share: float, u_turns: int, forbidden: int, conforming: bool, rejected: bool, issues: list[str]`
  - `check(graph, path, req: RouteRequest) -> Check`
  - `to_proposal(graph, path, check: Check, pid: str) -> tuple[RouteProposal, str]` (proposition + texte GPX ; géométrie simplifiée à ~3 m, profil via `profile()` converti)

Règles de `check` (spec 6.6) :
- distance et D+/D− : `analyze_gpx(to_gpx(...).encode())` ;
- `reused_share` : longueur des arêtes parcourues une 2ᵉ fois (n'importe quel sens) / longueur totale, en excluant pour une boucle le tronc commun : arêtes du début du chemin réempruntées à la fin, jusqu'à 500 m cumulés ; en A→B aucun tronc ;
- `u_turns` : pas `(e, s)` suivi de `(e, not s)` dont le nœud de jonction a `degree > 1` ;
- `forbidden` : arêtes dont `cls` est None (garde-fou, doit rester 0) ;
- `rejected = reused_share > 0.10 (boucle) ou > 0 (A→B) ou u_turns > 0 ou forbidden > 0` ;
- `conforming` : non rejeté, distance (boucle) dans ±5 %, D+ (cible) dans ±15 % ou ±30 m si cible < 200 ;
- `issues` en français, avec chiffres, ex. `"D+ 380 m pour 300 m demandés (+27 %)"`, `"Distance 13,1 km pour 12 km demandés (+9 %)"`, `"14 % du parcours repris"` ;
- `car_free_share` = part de longueur en `car_free` ou `steps`.

- [ ] **Step 1: Write the failing tests**

```python
def test_gpx_round_trip_through_analyze_gpx():
    s = analyze_gpx(to_gpx(points_of(g, square_loop), "Boucle").encode())
    assert s.distance_km == pytest.approx(4.0, abs=0.05) and s.warnings == []

def test_gpx_has_osm_attribution_and_no_time():
    text = to_gpx(pts, "x"); assert "contributeurs OpenStreetMap" in text and "<time>" not in text

def test_out_and_back_rejected():
    c = check(g, [(1, True), (2, True), (2, False), (1, False)], loop_req(km=4))   # aller-retour
    assert c.rejected and c.u_turns == 1

def test_start_trunk_up_to_500m_allowed(): ...      # tronc de 400 m réemprunté → reused_share == 0, conforme
def test_trunk_over_500m_counts(): ...              # tronc de 800 m → 300 m comptés

def test_dead_end_u_turn_allowed(): ...             # demi-tour au bout d'un cul-de-sac (degree 1) → u_turns == 0

def test_distance_out_of_tolerance_flagged():
    c = check(g, loop_4_3km, loop_req(km=4))          # +7,5 %
    assert not c.conforming and not c.rejected and c.issues == ["Distance 4,3 km pour 4 km demandés (+8 %)"]

def test_small_target_uses_30m_band(): ...          # cible 100 m, obtenu 125 m → conforme ; 135 m → non
def test_car_free_share(): ...                       # moitié path, moitié residential → 0,5
```

(Format des nombres : virgule décimale, pourcentage arrondi à l'entier ; fixer les chaînes exactes dans les tests.)

- [ ] **Step 2: Run** `uv run pytest tests/parcours/test_trace.py -q` → FAIL.
- [ ] **Step 3: Implement** `trace.py` (gpxpy pour écrire le GPX).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(parcours): trace GPX et contrôle de fiabilité`.

---

### Tâche 7 : recherche (coût, A\*, A→B, boucles)

**Files:**
- Create: `coach/parcours/search.py`
- Test: `tests/parcours/test_search.py`

**Interfaces:**
- Consumes: `Graph`, `snap` (tâche 5) ; `check`, `to_proposal`, `Check`, `Step` (tâche 6) ; `PROFILES` (tâche 3) ; `RouteRequest`, `RouteResult` (tâche 1).
- Produces:
  - `@dataclass CostParams: profile: dict[CostClass,float], forest: bool, relief_mode: Literal["flat","climb","neutral"], k: float, used: dict[int, float]` (pénalité par arête)
  - `edge_cost(graph, edge_id, forward, p: CostParams) -> float` — formule du spec 6.5 : `longueur × facteur_classe × (1,5 si forest et forest_share < 0,5) × terme_relief × (1 + used.get(id, 0))` ; `terme_relief` = `max(0.3, 1 − k·montée/longueur)` (climb), `1 + k·(montée+descente)/longueur` (flat), `1` (neutral)
  - `astar(graph, src: int, dst: int, p: CostParams) -> list[Step] | None` (heuristique : distance à vol d'oiseau × min des facteurs du profil × 0,3 pour rester admissible)
  - `search_a_to_b(graph, src, dst, req, deadline: float) -> list[tuple[list[Step], Check]]` (≤ 3 variantes, pénalité `used` = 1,0 sur les arêtes déjà proposées ; variante gardée si recouvrement ≤ 70 %)
  - `search_loops(graph, start: int, req, deadline: float, cancelled: Callable[[], bool], rng: random.Random) -> list[tuple[list[Step], Check]]`
  - `rank(cands, req) -> list[tuple[list[Step], Check]]` : conformes d'abord ; puis pour `target` écart relatif |distance| + |D+| ; pour `flat` D+ croissant ; pour `max` D+ décroissant ; à égalité `car_free_share` décroissant ; les rejetés jamais rendus.
  - `SEARCH_BUDGET_S = 10.0`

Algorithme des boucles (le spec 6.5 ne le fixe pas complètement ; voici la version à coder) :

```
directions = 12 caps répartis sur 360°, mélangés par rng
pour chaque cap θ tant que deadline et len(retenues) < req.count :
    n_wp = 2 si distance ≤ 15 km sinon 3
    r = distance / (2π) ; k = valeur initiale selon le mode (target : 0 puis ajusté)
    jusqu'à 8 itérations (dichotomie sur r, bornes [0,3 ; 2,5] × distance/(2π)) :
        points de passage à r autour du départ, angles θ, θ+120°… (n_wp ; écart ±15° tiré par rng), accrochés par snap
        chemin = A*(départ→P1) + A*(P1→P2) [+ A*(P2→P3)] + A*(Pn→départ), avec used += 4 sur chaque arête prise
        c = check(...)
        si distance dans ±5 % : sortir ; sinon ajuster r
    si mode target et D+ hors tolérance : jusqu'à 3 réajustements de k (×1,8 ou ÷1,8, mode climb/flat selon le signe) en reprenant la dichotomie
    si not c.rejected et recouvrement ≤ 50 % avec chaque retenue : retenir
si aucune conforme : garder le meilleur candidat non rejeté (marqué non conforme)
```

`recouvrement(a, b)` = longueur des arêtes communes / longueur de la plus courte.

- [ ] **Step 1: Write the failing tests** (graphes synthétiques de `tests/parcours/factories.py` : grille 20 × 20 de 200 m)

```python
def test_astar_prefers_trails_over_road():
    g = grid_with_road_shortcut()        # ligne directe en residential, détour de +20 % en path
    path = astar(g, A, B, params(car_free=True))
    assert all(g.edges[e].cls == "car_free" for e, _ in path)

def test_soft_profile_takes_short_road_but_not_major_road(): ...

def test_loop_hits_distance_and_has_no_reuse():
    res = search_loops(grid(), CENTER, loop_req(km=6), deadline=time.monotonic() + 5, cancelled=never, rng=Random(1))
    assert 3 <= len(res) <= 5
    for path, c in res: assert c.conforming and c.reused_share <= 0.10 and c.u_turns == 0

def test_loops_are_diverse(): ...         # recouvrement deux à deux ≤ 50 %

def test_target_d_plus_on_hilly_grid():
    res = search_loops(hilly_grid(), CENTER, loop_req(km=6, d_plus=150), ...)
    assert any(c.conforming for _, c in res)

def test_flat_ranks_lowest_d_plus_first(): ...
def test_loop_no_conforming_returns_flagged_best():
    res = search_loops(tiny_grid(total_km=3), CENTER, loop_req(km=20), ...)
    assert len(res) == 1 and not res[0][1].conforming and res[0][1].issues

def test_a_to_b_variants_limited_to_3_and_distinct(): ...
def test_cancelled_returns_early(): ...   # cancelled() vrai dès le départ → lève JobCancelled
```

- [ ] **Step 2: Run** `uv run pytest tests/parcours/test_search.py -q` → FAIL.
- [ ] **Step 3: Implement** `search.py` (`heapq`, pas de bibliothèque de graphes).
- [ ] **Step 4: Run** → PASS, et `uv run pytest tests/parcours -q --durations=5` : aucun test > 10 s.
- [ ] **Step 5: Commit** `feat(parcours): A*, boucles et itinéraires A→B`.

---

### Tâche 8 : service `generate_routes` et tâche de fond

**Files:**
- Create: `coach/services/parcours.py`, `tests/fixtures/parcours/make_fixture.py`, `tests/fixtures/parcours/` (réponse Overpass `.json.gz` + tuiles PNG d'une petite zone réelle, ~3 × 3 km de chemins forestiers, committées)
- Test: `tests/services/test_parcours.py`

**Interfaces:**
- Consumes: `ZoneStore`, `request_bbox`, `JobCancelled` (tâche 4) ; `build_graph`, `component_with`, `snap`, `ForestIndex` (tâches 3, 5) ; `search_loops`, `search_a_to_b`, `rank`, `SEARCH_BUDGET_S` (tâche 7) ; `to_proposal` (tâche 6).
- Produces:
  - `Stage = Literal["zone", "graphe", "recherche"]`
  - `generate_routes(req: RouteRequest, *, store: ZoneStore, progress: Callable[[Stage], None] = …, cancelled: Callable[[], bool] = …, seed: int | None = None) -> tuple[RouteResult, dict[str, str]]` (résultat + GPX par id de proposition). Si aucune proposition : `RouteResult(proposals=[], message="Aucune boucle de 12 km ici ; essaie une autre distance ou décoche Sans voiture")` (texte adapté au type et aux réglages).
  - `@dataclass JobState: id: str, status: Literal["running","done","error","cancelled"], stage: Stage | None, error: str | None, result: RouteResult | None`
  - `class ParcoursRunner(store_factory: Callable[[], ZoneStore] = default_store)` : `start(req) -> str` (annule le job en cours, lance un thread démon), `state(job_id) -> JobState | None` (seul le dernier job et le précédent sont connus), `gpx(job_id, proposal_id) -> str | None`, `clear_cache() -> None` (refusé avec `ParcoursError("Une génération est en cours")` pendant un job).
  - Toute `CoachError` devient `status="error"`, `error=str(exc)` ; une autre exception est journalisée (`logging`) et donne `error="Erreur inattendue pendant la génération"`.

- [ ] **Step 1: Write the fixture script** `make_fixture.py` : télécharge une fois (réseau) une zone choisie (coordonnées en constante, forêt périurbaine) via `HttpDownloader`, écrit les fichiers dans le format du cache de `ZoneStore` ; un `FixtureDownloader` dans le test sert ces fichiers et échoue sur tout autre appel. Lancer `uv run python tests/fixtures/parcours/make_fixture.py` et committer le résultat (< 2 Mo).
- [ ] **Step 2: Write the failing tests**

```python
def test_generate_loop_end_to_end_on_fixture():
    res, gpx = generate_routes(loop_req(km=5, start=FIXTURE_START), store=fixture_store(), seed=1)
    assert 3 <= len(res.proposals) <= 5
    for p in res.proposals:
        assert p.conforming and p.car_free_share > 0.5 and p.id in gpx
        assert analyze_gpx(gpx[p.id].encode()).distance_km == pytest.approx(p.distance_km, abs=0.01)

def test_no_forbidden_way_used(): ...           # tous les way_id des chemins rendus sont absents de la liste des ways exclus de la fixture

def test_progress_stages_in_order(): assert stages == ["zone", "graphe", "recherche"]

def test_job_error_message():
    runner = ParcoursRunner(lambda: fixture_store()); jid = runner.start(loop_req(km=5, start=SEA_POINT))
    _wait(runner, jid); s = runner.state(jid)
    assert s.status == "error" and s.error == "Aucun chemin praticable près de ce point"

def test_new_job_cancels_previous():
    slow = SlowStore(); runner = ParcoursRunner(lambda: slow)
    a = runner.start(req); b = runner.start(req); _wait(runner, b)
    assert runner.state(a).status == "cancelled" and runner.state(b).status == "done"

def test_gpx_lookup(): ...                     # gpx(jid, pid) renvoie le texte ; pid inconnu → None
def test_clear_cache_refused_while_running(): ...
```

- [ ] **Step 3: Run** `uv run pytest tests/services/test_parcours.py -q` → FAIL.
- [ ] **Step 4: Implement** `coach/services/parcours.py` (verrou + `threading.Event` d'annulation par job, à la manière de `HistoryRunner` dans `coach/services/history.py`).
- [ ] **Step 5: Run** → PASS.
- [ ] **Step 6: Commit** `feat(parcours): service de génération et tâche de fond`.

---

### Tâche 9 : API HTTP

**Files:**
- Modify: `coach/api/app.py` (création d'un `ParcoursRunner` dans `create_app`, paramètre injectable `parcours_runner: ParcoursRunner | None = None` ; routes dans le routeur `api` existant ; `ParcoursError` est déjà couverte par le gestionnaire `CoachError` → 422 `invalid` ; ajouter `ZoneUnavailable` → 503 `parcours_unavailable` **avant** `CoachError`)
- Create: `coach/parcours/geocode.py` (`search_places(q: str, *, client: httpx.Client | None = None) -> list[Place]`, `Place(BaseModel): name: str, lat: float, lon: float` ; Nominatim `https://nominatim.openstreetmap.org/search?format=jsonv2&limit=5&accept-language=fr&q=…`, `User-Agent` de l'appli, au plus 1 requête par seconde via un verrou + horodatage)
- Test: `tests/api/test_parcours_api.py`, `tests/parcours/test_geocode.py`

**Interfaces:**
- Consumes: `ParcoursRunner`, `JobState` (tâche 8) ; `RouteRequest` (tâche 1).
- Produces (front) :
  - `POST /api/parcours/jobs` corps `RouteRequest` → `{"id": str}` (202)
  - `GET /api/parcours/jobs/{id}` → `JobState` en JSON ; 404 `{"code":"not_found"}` si inconnu
  - `GET /api/parcours/jobs/{id}/proposals/{pid}.gpx` → `application/gpx+xml`, `Content-Disposition: attachment; filename="parcours-<pid>.gpx"` ; 404 sinon
  - `DELETE /api/parcours/cache` → `{"status":"cleared"}` ; 422 si un job tourne
  - `GET /api/parcours/geocode?q=` (`q` de 2 à 200 caractères) → `list[Place]` ; 503 `parcours_unavailable` si Nominatim ne répond pas

- [ ] **Step 1: Write the failing tests** (`make_client(parcours_runner=FakeRunner())` : le faux enregistre les requêtes et sert un `JobState` figé)

```python
def test_post_job_returns_id(make_client): assert c.post("/api/parcours/jobs", json=LOOP).status_code == 202
def test_post_job_validation_422(make_client): ...         # distance 2 km → 422, code "invalid"
def test_get_job_state(make_client): ...
def test_unknown_job_404(make_client): assert c.get("/api/parcours/jobs/zzz").status_code == 404
def test_download_gpx_headers(make_client): ...            # type et nom de fichier
def test_clear_cache(make_client): ...
def test_parcours_requires_pin_in_lan(make_client): ...     # même protection que les autres routes
def test_geocode_proxies_nominatim(make_client): ...       # transport httpx simulé ; aucun en-tête ni paramètre avec des données personnelles
```

- [ ] **Step 2: Run** `uv run pytest tests/api/test_parcours_api.py tests/parcours/test_geocode.py -q` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `uv run pytest -q` (toute la suite) → PASS.
- [ ] **Step 5: Commit** `feat(api): routes du générateur de parcours`.

---

### Tâche 10 : commande de calage du D+

Écart assumé au spec 6.6 : la commande prend des **fichiers GPX** exportés de Garmin Connect (altitude
barométrique de la montre) plutôt que de télécharger les activités via `garminconnect`, ce qui évite
d'ajouter une méthode au port Garmin pour un outil de développement.

**Files:**
- Create: `coach/parcours/calibration.py`
- Modify: `coach/cli.py` (commande `parcours-calage`)
- Test: `tests/parcours/test_calibration.py`

**Interfaces:**
- Consumes: `ZoneStore`, `default_store` (tâche 4) ; `ElevationGrid` (tâche 2) ; `resample` (tâche 1) ; `analyze_gpx`, `to_gpx` (tâche 6).
- Produces:
  - `SIGMAS = (1.0, 1.5, 2.0, 3.0)`
  - `@dataclass CalibrationRow: file: str, reference_m: int, computed_m: dict[float, int]`
  - `calibrate(files: list[Path], store: ZoneStore, sigmas=SIGMAS) -> tuple[list[CalibrationRow], dict[float, float]]` (score par σ = moyenne des `|ln(calculé / référence)|`)
  - CLI : `coach parcours-calage FICHIER.gpx [FICHIER.gpx ...]` affiche un tableau (fichier, D+ montre, D+ calculé par σ) puis le score par σ et le σ conseillé ; rappelle l'objectif « écart moyen ≤ 10 % ».

- [ ] **Step 1: Write the failing tests** (`fixture_store()` de la tâche 8 et le GPX synthétique `tests/fixtures/gpx/climb.gpx` déplacé sur la zone de la fixture, ou un GPX dédié généré dans la zone)

```python
def test_score_zero_when_equal(): assert _score([100], [100]) == 0
def test_calibrate_returns_one_value_per_sigma(): rows, scores = calibrate([gpx], fixture_store()); assert set(scores) == set(SIGMAS)
def test_cli_prints_table(cli_runner): ...                  # typer CliRunner ; sortie contient « σ conseillé »
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**. **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(parcours): commande de calage du D+`.

---

### Tâche 11 : page « Parcours » dans le front

**Files:**
- Modify: `web/package.json` (`leaflet`, `@types/leaflet` en devDependencies comme le reste), `web/src/lib/api.ts` (types + fonctions), `web/src/App.svelte` (route `"parcours"`, hors `READONLY`, page chargée par `{#await import("./routes/Parcours.svelte")}` comme `Connection`, pour que le build mobile n'embarque ni la page ni Leaflet), `web/src/components/Sidebar.svelte` (entrée « Parcours » après « Statistiques », hors `READONLY`), `web/src/components/Icon.svelte` (icône `map`)
- Create: `web/src/routes/Parcours.svelte`, `web/src/components/parcours/RouteMap.svelte`, `web/src/components/parcours/RouteForm.svelte`, `web/src/components/parcours/ProposalCard.svelte`, `web/src/test/RouteMapStub.svelte`
- Test: `web/src/routes/Parcours.test.ts`, `web/src/components/Sidebar.test.ts` (cas ajouté), `web/src/App.test.ts` (route)

**Interfaces:**
- Consumes: routes HTTP de la tâche 9.
- Produces (`api.ts`) : types `LatLon`, `RouteRequest`, `RouteProposal`, `JobState`, `Place` (miroirs exacts des modèles Python) ; `api.parcoursStart(req) => post<{id:string}>("/parcours/jobs", req)`, `api.parcoursState(id)`, `api.parcoursGpxUrl(jobId, pid): string`, `api.parcoursClearCache()`, `api.parcoursGeocode(q)`.
- `RouteMap.svelte` props : `start: LatLon | null`, `end: LatLon | null`, `proposals: RouteProposal[]`, `selected: string | null`, `onpick: (p: LatLon) => void` ; charge Leaflet par `import("leaflet")` + `leaflet/dist/leaflet.css` ; fond `https://tile.openstreetmap.org/{z}/{x}/{y}.png`, attribution « © contributeurs OpenStreetMap » ; tracé sélectionné en couleur d'accent avec bornes km et flèche de sens, autres en gris.
- `RouteForm.svelte` : Boucle / A→B, recherche de lieu (liste des résultats de `parcoursGeocode`, 300 ms d'attente avant appel), bouton « Ma position » (`navigator.geolocation`), distance (3–60, masquée en A→B), D+ (Plat / Cible + valeur / Max), cases « Sans voiture » (cochée) et « Forêt de préférence », bouton « Générer ». Dernier départ mémorisé sous la clé `localStorage` `parcours.start`.
- `ProposalCard.svelte` : « 12,2 km · D+ 158 m », badge « ✓ conforme » ou « ⚠ hors tolérance » + `issues`, lignes « sans voiture 92 % », « repris 3 % », « forêt 40 % ».
- `Parcours.svelte` : sondage de `parcoursState` toutes les 1 s tant que `status === "running"` (arrêt au démontage), libellés d'étape « Téléchargement de la zone… » / « Construction du graphe… » / « Recherche des parcours… », message `result.message` si aucune proposition, profil via `ElevationProfile` (`profile` converti en `[km, ele][]`, `segments=[]`, `stations=[]`), bouton « Télécharger le GPX » (lien vers `parcoursGpxUrl`), bouton discret « Vider le cache des zones ».

- [ ] **Step 1: Install** `cd web && npm install leaflet @types/leaflet --save-dev` (versions exactes épinglées, comme les autres).
- [ ] **Step 2: Write the failing tests** (`vi.mock("../components/parcours/RouteMap.svelte", () => import("../test/RouteMapStub.svelte"))`, `fetch` simulé comme dans `Stats.test.ts`)

```ts
test("le menu Parcours apparaît hors lecture seule", ...);          // Sidebar.test.ts : lien #/parcours présent ; absent si READONLY (readonly.test.ts)
test("génère : envoie la requête attendue", async () => {
  // clic sur la carte (événement simulé par le bouchon) → départ ; distance 12 ; Générer
  expect(lastBody("/api/parcours/jobs")).toEqual({ kind: "loop", start: { lat: 48.84, lon: 2.43 }, distance_km: 12,
    elevation: { mode: "flat" }, terrain: { car_free: true, forest: false }, count: 5 });
});
test("affiche l'étape pendant le calcul puis les fiches", ...);    // « Téléchargement de la zone… » puis 3 fiches
test("badge hors tolérance avec la raison", ...);                   // texte « D+ 380 m pour 300 m demandés (+27 %) »
test("message quand aucune proposition", ...);
test("erreur du job affichée", ...);                                // status error → texte de `error`
test("lien GPX", ...);                                              // href = /api/parcours/jobs/<id>/proposals/<pid>.gpx
```

- [ ] **Step 3: Run** `cd web && npx vitest run src/routes/Parcours.test.ts` → FAIL.
- [ ] **Step 4: Implement** les composants (styles et variables CSS existants de `app.css`, mise en page liste à gauche / carte à droite, empilée sous 768 px).
- [ ] **Step 5: Run** `cd web && npm test && npm run build && npm run build:mobile` → PASS ; vérifier que le build mobile ne contient pas Leaflet (`grep -r leaflet ../coach/web_dist` côté mobile, ou dossier de sortie mobile).
- [ ] **Step 6: Vérifier dans l'appli** : `uv run coach start`, ouvrir `#/parcours`, générer une boucle de 8 km près de chez soi, télécharger le GPX et l'ouvrir dans un visualiseur.
- [ ] **Step 7: Commit** `feat(web): page Parcours avec carte et fiches de contrôle`.

---

### Tâche 12 : packaging, documentation, test réel

**Files:**
- Modify: `packaging/windows/coachcloclo.spec` (seulement si l'installateur construit échoue à importer numpy/PIL ; sinon ne rien changer), `README.md` (paragraphe « Parcours » : ce qu'il fait, données OSM/Tilezen téléchargées à la demande, cache, mention OSM, `coach parcours-calage`), `ROADMAP.md` (cocher / ajouter « Générateur de parcours autonome » et noter « Parcours depuis une séance » à faire)
- Create: `tests/parcours/test_live.py` (`@pytest.mark.live` : vraie zone, une boucle de 6 km, au moins une proposition conforme)

- [ ] **Step 1: Write** `test_live.py` ; lancer `uv run pytest -m live tests/parcours/test_live.py -q` → PASS (réseau requis).
- [ ] **Step 2: Build** `uv run --group desktop pyinstaller --noconfirm packaging/windows/coachcloclo.spec`, lancer `dist/CoachCloclo/CoachCloclo.exe`, générer une boucle ; noter la taille du dossier avant/après dans le message de commit.
- [ ] **Step 3: Docs** README et ROADMAP.
- [ ] **Step 4: Run** `uv run pytest -q` et `cd web && npm test` → PASS.
- [ ] **Step 5: Commit** `docs: générateur de parcours (README, roadmap) et test réel`.
