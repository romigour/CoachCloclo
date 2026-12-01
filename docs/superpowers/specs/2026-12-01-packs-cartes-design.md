# Packs de cartes préchargés (Nancy d'abord) : conception

Date : 2026-12-01. Complète la conception du générateur de parcours
(`2026-11-30-generateur-parcours-design.md`).

## 1. Intention

Les serveurs Overpass publics sont souvent saturés. Le 2026-12-01, `overpass-api.de`
répondait « at capacity » et `overpass.kumi.systems` ne répondait pas. Dans ce cas, une
première génération dans une zone nouvelle échoue avec « Le service de cartes est
saturé ».

L'utilisateur génère surtout autour de **Nancy**. Il veut que les cartes de cette zone
soient téléchargées **une fois pour toutes**, hébergées sur **son GitHub**
(`romigour/CoachCloclo`), et que **toute installation** de CoachCloclo s'en serve
automatiquement. Ainsi, générer autour de Nancy ne dépend plus d'Overpass.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs :**
- Un pack « nancy » qui couvre un carré de 30 × 30 km centré sur le centre de Nancy
  (48.6921, 6.1844), soit 15 km dans chaque direction. Il contient les chemins OSM et
  l'altitude.
- Une installation qui génère dans la zone du pack sans ce pack le télécharge depuis
  GitHub, l'installe dans son cache, puis génère sans jamais appeler Overpass pour les
  carreaux couverts.
- Les données d'un pack **ne périment pas**. Il n'y a pas de rafraîchissement à 90 jours
  pour elles.
- On peut ajouter un lieu plus tard en publiant un nouveau pack, **sans nouvelle version
  de l'application**.
- Une commande construit un pack. Elle est patiente avec Overpass : elle réessaie et
  utilise les serveurs de secours, même si cela prend longtemps.

**Non-objectifs (plus tard) :**
- d'autres lieux que Nancy ;
- le renouvellement périodique des packs, par exemple tous les N mois ;
- une interface pour gérer ou supprimer les packs ;
- un fonctionnement hors ligne dès l'installation.

**Anti-objectifs :**
- **Casser les mises à jour de l'application.** L'updater (`coach/desktop/updater.py`),
  `install.ps1` et `install.sh` lisent `releases/latest`. La release des cartes ne doit
  **jamais** devenir la « latest ».
- **Faire grossir l'historique Git.** Aucune donnée de carte ne doit être commitée dans
  le dépôt.
- **Rendre la génération moins fiable qu'aujourd'hui.** Si GitHub est injoignable ou si
  le pack est corrompu, on retombe sur le comportement actuel (Overpass), avec un message
  clair.
- **Installer un fichier non vérifié.** On vérifie le SHA-256 du pack et les chemins de
  l'archive (pas de « zip slip »).

## 3. Contraintes

- Le cache actuel (`data_dir()/parcours/`) est déjà sous forme de fichiers :
  - `osm/<i>_<j>.json.gz` contient `{"fetched_at", "payload"}` ;
  - `elevation/13/<x>/<y>.png` contient une tuile d'altitude, et `<y>.none` marque une
    tuile sans données ;
  - les carreaux OSM sont fixes, de 0,1°.

  Un pack est un extrait de ce cache, au même format.
- La taille estimée du pack Nancy est de 40 à 60 Mo. Ce chiffre s'appuie sur la région
  parisienne, à 2 ou 3 Mo par carreau OSM compressé ; Nancy est moins dense. Le pack
  comprend environ 20 carreaux OSM et une centaine de tuiles d'altitude. GitHub limite
  chaque fichier de release à 2 Go, donc il n'y a pas de problème.
- Licence ODbL : l'attribution « © contributeurs OpenStreetMap » doit accompagner le
  pack, dans `manifest.json` et dans la description de la release.
- Les dépendances déjà présentes suffisent : `httpx`, `zipfile` et `hashlib` de la
  bibliothèque standard. Les imports lourds restent paresseux, comme aujourd'hui (le test
  `test_httpx_not_loaded_at_startup` existe).

## 4. Approches considérées

- **A. Pack joint à une release GitHub dédiée, téléchargé à la demande. Choisie.**
  - Pour : l'installateur ne grossit pas, l'historique Git non plus, on ajoute ou
    renouvelle un lieu sans version de l'app, et GitHub est fiable et rapide.
  - Contre : il faut Internet la première fois.
- **B. Pack embarqué dans l'installateur et la wheel.**
  - Pour : hors ligne dès l'installation.
  - Contre : environ 50 Mo de plus à chaque mise à jour de l'app, et le renouvellement
    des cartes est lié aux versions de l'app. Lourd dès qu'on ajoute des lieux.
- **C. Données commitées dans le dépôt, lues via `raw.githubusercontent.com`.**
  - Contre : l'historique grossit d'environ 50 Mo à chaque renouvellement, et GitHub
    limite les fichiers à 100 Mo. Écartée.

L'utilisateur a choisi **A**. Il a confirmé que les données d'un pack ne périment pas
pour l'instant.

## 5. Conception

### 5.1 Où vivent les packs sur GitHub

- **Une seule release, au tag fixe `cartes`**, dans `romigour/CoachCloclo`.
- Elle est **marquée « pre-release »**. C'est ce qui l'exclut de `releases/latest` :
  l'API GitHub ne renvoie jamais une pre-release comme latest.
- Ses fichiers joints :
  - `catalogue.json` : la liste des packs disponibles ;
  - `nancy-2026-12.zip` : le pack, nommé `<lieu>-<AAAA-MM>.zip`.
- URL stable, sans passer par l'API, donc sans limite de débit de l'API :
  `https://github.com/romigour/CoachCloclo/releases/download/cartes/<fichier>`.

`catalogue.json` :

```json
{
  "version": 1,
  "attribution": "© contributeurs OpenStreetMap (ODbL), altitude Tilezen/Mapzen Terrarium",
  "packs": [
    {
      "id": "nancy-2026-12",
      "nom": "Nancy",
      "bbox": [48.557, 5.980, 48.827, 6.389],
      "fichier": "nancy-2026-12.zip",
      "taille": 52428800,
      "sha256": "…",
      "cree_le": "2026-12-01"
    }
  ]
}
```

Plus tard, renouveler un lieu consistera à publier `nancy-2027-06.zip` et à remplacer son
entrée dans le catalogue, puisque l'`id` change. Ce mécanisme est hors du périmètre de
cette version. Le format le permet déjà.

### 5.2 Contenu d'un pack (zip)

```
manifest.json               # id, nom, bbox, cree_le, attribution, listes des fichiers
osm/<i>_<j>.json.gz         # même format que le cache, avec "pack": "<id>" en plus
elevation/13/<x>/<y>.png    # ou <y>.none
```

Ce que couvre le pack :
- **OSM :** tous les carreaux de 0,1° qui touchent la bbox (fonction `carreaux(bbox)`).
- **Altitude :** les tuiles z13 de la bbox, plus une tuile de marge, comme
  `ZoneStore.elevation_tiles`.

Une boucle dont l'emprise (`request_bbox`) reste dans la bbox est donc entièrement
couverte. Une grande boucle partant près du bord déborde : les carreaux manquants passent
par Overpass, comme aujourd'hui.

### 5.3 Pas de péremption pour les données d'un pack

- Un carreau OSM dont le document porte `"pack": "<id>"` est toujours considéré comme
  frais par `_read_osm`.
- Les tuiles d'altitude ne périment déjà jamais.

### 5.4 Côté application : obtenir le pack à la demande

Dans `ZoneStore.load`, **avant** d'appeler Overpass pour les carreaux manquants ou
périmés :

1. Lire le catalogue.
   - Copie locale : `parcours/packs/catalogue.json`, relue sur GitHub si elle a plus de
     24 h.
   - Si GitHub ne répond pas, utiliser la copie locale. S'il n'y en a pas, aucun pack :
     on continue avec Overpass.
2. Si un pack du catalogue **couvre au moins un des carreaux manquants** et **n'est pas
   déjà installé** (`parcours/packs/installes.json`), le télécharger.
   - La progression affichée est « Téléchargement des cartes de Nancy (12/50 Mo) ».
   - Le téléchargement est annulable, comme les autres.
3. Vérifier le SHA-256, puis vérifier que chaque chemin de l'archive est l'un des chemins
   attendus (`osm/…`, `elevation/13/…`, `manifest.json`). Ensuite, extraire dans le cache
   avec une écriture atomique, sous le verrou de chaque fichier.
   - Un fichier déjà présent dans le cache est **remplacé** par celui du pack.
   - Enfin, noter l'`id` dans `installes.json`.
4. Relire le cache, puis appeler Overpass seulement pour ce qui manque encore.

**En cas d'échec** (GitHub injoignable, SHA-256 faux, archive invalide) :
- on journalise l'erreur ;
- on supprime le fichier temporaire ;
- on continue avec Overpass, comme aujourd'hui ;
- on ne note pas le pack comme installé, pour qu'il soit retenté à la génération
  suivante.

Les tests utilisent un téléchargeur factice, comme `Downloader` aujourd'hui. Aucun test
n'appelle le réseau, sauf ceux marqués `live`.

### 5.5 Overpass plus patient

Ce changement sert à la construction des packs, et il améliore aussi l'application :
- **Ajouter un serveur de secours :** `https://maps.mail.ru/osm/tools/overpass/api/interpreter`.
  Le 2026-12-01, c'était le seul qui répondait.
- **Réessayer avec un délai croissant** sur 429, 502, 503, 504 et les délais dépassés :
  - **dans l'application**, un premier tour sur la liste des serveurs, puis au plus deux
    nouveaux tours, après une pause de 10 s puis de 20 s. Pendant chaque pause,
    l'application affiche « Serveur de cartes saturé, nouvel essai dans 10 s ». Les
    serveurs sont essayés dans cet ordre : overpass-api.de, maps.mail.ru, kumi.systems ;
  - **dans la commande de construction**, beaucoup plus de tours, jusqu'à environ
    20 minutes par carreau.

  L'annulation reste prise en compte pendant les pauses.

### 5.6 Construire et publier un pack

Une nouvelle commande CLI :

```
coach parcours-pack nancy --centre 48.6921,6.1844 --rayon-km 15 --sortie dist/cartes/
```

Elle produit :
- `nancy-AAAA-MM.zip` ;
- l'entrée de catalogue correspondante, avec la taille et le SHA-256 ;
- un `catalogue.json` mis à jour, à partir de celui de la release s'il existe.

Elle télécharge dans un **cache temporaire neuf**, pour ne pas reprendre de vieux
carreaux de l'utilisateur, avec la patience décrite en 5.5. Elle reprend là où elle s'est
arrêtée si on la relance avec le même dossier de travail.

**Publication.** Pour cette première fois, c'est manuel et documenté dans le README. On
crée ou met à jour la release `cartes` en pre-release, puis on y joint le zip et
`catalogue.json`, soit par l'interface web de GitHub, soit avec
`gh release upload cartes … --clobber`. Ce n'est pas automatisé dans la CI.

## 6. Décisions prises par le concepteur (à vérifier par l'utilisateur)

- **Construire le vrai pack Nancy fait partie du travail.** On lance `coach parcours-pack`
  en fin de plan, ce qui donne la taille réelle et le SHA-256.
  - La **publication** (créer la release `cartes` et y joindre les fichiers) est un acte
    public : elle attend l'accord explicite de l'utilisateur au moment voulu. Il peut la
    faire lui-même par l'interface web de GitHub, ou laisser `gh` le faire s'il est
    installé et connecté.
  - Tant que rien n'est publié, l'application ne trouve pas de catalogue et fonctionne
    comme aujourd'hui.
- **Dépôt hébergeant les packs :** `romigour/CoachCloclo` par défaut. On peut le changer
  avec la même variable d'environnement que l'updater (`COACH_UPDATE_REPO`), pour qu'un
  fork ou un essai ne tire pas les packs du dépôt officiel.
- **`ZoneStore.load` reste « tout ou rien ».** Si, une fois le pack installé, Overpass
  échoue sur des carreaux hors du pack (grande boucle qui déborde), la génération échoue
  avec le message actuel, comme aujourd'hui. On n'utilise pas de résultat partiel.
- **Un carreau marqué `pack` n'est jamais retéléchargé par Overpass.** Il est toujours
  frais. Seul un pack plus récent peut le remplacer.

## 7. Ce qui est laissé au constructeur

- Les noms exacts des modules. Suggestion : `coach/parcours/packs.py` pour le catalogue,
  le téléchargement et l'installation ; la commande CLI dans `coach/cli.py`.
- La façon de brancher les packs dans `ZoneStore`. Par exemple, un objet `Packs`
  optionnel passé à `ZoneStore`, branché par `default_store()`, et absent par défaut des
  tests existants.
- Les détails du délai croissant, dans les limites fixées en 5.5.
- Le libellé exact des messages de progression, en français et sur le ton de l'app.
