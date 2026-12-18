# CoachCloclo

Application locale qui génère tes plans d'entraînement running/trail à partir de tes données Garmin, avec Claude. Tout tourne sur ta machine ; par défaut, tes données ne quittent pas ton ordinateur (hormis les appels à Garmin et à Claude). Tu peux en option les stocker dans le cloud, sur ta propre base Turso, pour retrouver les mêmes données sur deux PC (voir [Stockage dans le cloud](#stockage-dans-le-cloud-turso)).

La page **Stats** (page d'accueil dès que des activités sont importées) présente toutes tes activités Garmin en huit sous-pages : Aperçu (chiffres clés, constats, régularité), Progression (efficacité, VO2max, FC à allure donnée, prédicteur de temps), Charge (volume, forme, fatigue, fraîcheur), Intensité (facile, moyen, dur), Records & courses, Autres sports, Calories et Chaussures. Période et sport se filtrent, et les principaux blocs se terminent par une phrase d'interprétation. L'onglet Chaussures suit l'usure de chaque paire associée à tes activités dans Garmin Connect, avec une date estimée de changement à ton rythme récent ; un bandeau, masquable, le rappelle sur l'Aperçu et Ma semaine quand une paire atteint 90 % de son seuil (700 km par défaut). Elle ne demande pas d'objectif : la synchronisation importe tes activités dès que Garmin est connecté, puis l'historique complet est importé en arrière-plan (reprise possible après une interruption, et « Réimporter l'historique » dans les Réglages).

**Disponibilités, imprévus et vélo.** À la création de l'objectif (et dans « Modifier l'objectif »), tu coches les jours où tu peux t'entraîner et, si tu veux, le jour de ta sortie longue : le plan ne place aucune séance ailleurs. Quand la vie s'en mêle, « Signaler un imprévu » enregistre une indisponibilité (vacances, déplacement), une blessure ou une maladie (avec ou sans date de reprise), une semaine allégée ou une fatigue : Claude propose aussitôt un ajustement, que tu valides ou refuses (refusé, le plan reste inchangé et l'imprévu reste enregistré). Pendant un arrêt sans date de reprise, la synchronisation ne propose plus d'ajustement ; « Signaler la reprise » produit une proposition de reprise progressive. Enfin, la case « Inclure du vélo » autorise Claude à remplacer au plus une séance facile par semaine par du vélo d'endurance douce (FC en zones 1-2), exporté sur la montre comme workout vélo, que tu rattaches ensuite à l'activité vélo correspondante.

**Plusieurs objectifs.** Ajouter, modifier ou retirer un objectif l'enregistre aussitôt, sans appel à Claude. Si ton plan est déjà validé, un bandeau « Mettre à jour l'entraînement » apparaît sur Objectifs et sur Ma semaine : lance-le une fois tes modifications terminées, Claude reçoit alors tous les changements d'un coup et propose un ajustement que tu valides ou refuses.

Découvrir l'application en images : [romigour.github.io/CoachCloclo/guide](https://romigour.github.io/CoachCloclo/guide/).

Prochaines idées d'amélioration : voir [ROADMAP.md](ROADMAP.md).

## Installation

### Windows (recommandé)

Télécharge `CoachCloclo-Setup-x.y.z.exe` depuis la [dernière release GitHub](https://github.com/romigour/CoachCloclo/releases/latest) et lance-le. L'installateur n'est pas signé : Windows SmartScreen peut afficher un avertissement, clique sur « Informations complémentaires » puis « Exécuter quand même ».

L'installation se fait pour ton compte seulement (aucun droit administrateur) et crée une icône sur le bureau. L'application démarre sans console, ouvre ton navigateur et place une icône près de l'horloge (menu : Ouvrir CoachCloclo, Vérifier les mises à jour, Quitter). Si le port 8765 est occupé, elle utilise un port entre 8766 et 8775.

Au premier lancement, un écran d'accueil installe et connecte Claude (avec ton abonnement) sans passer par un terminal, puis connecte Garmin. Tu peux cliquer sur « Passer pour l'instant » pour l'étape Claude.

Journal : `%LOCALAPPDATA%\CoachCloclo\CoachCloclo\logs\coachcloclo.log`.

### Installation avancée (terminal)

- **Windows (PowerShell)** : `irm https://raw.githubusercontent.com/romigour/CoachCloclo/master/install.ps1 | iex`
- **macOS / Linux** : `curl -LsSf https://raw.githubusercontent.com/romigour/CoachCloclo/master/install.sh | bash`

Le script installe `uv` si besoin, installe CoachCloclo à partir de la wheel de la [dernière release GitHub](https://github.com/romigour/CoachCloclo/releases/latest) (front déjà compilé), lance `coach doctor --fix`, puis `coach start` si tout est vert. Il ne te demande jamais d'identifiant lui-même : `doctor --fix` ouvre `claude` dans ton terminal (« Connecte-toi dans Claude puis tape /exit pour revenir »), puis `coach login-garmin` (connexion Garmin, avec MFA éventuel), et revérifie tout.

Options : `COACH_SOURCE` (chemin ou URL d'une wheel, à la place de la dernière release), `COACH_INSTALL_NO_START=1` (ne lance pas l'app), `COACH_INSTALL_OFFLINE=1` (doctor sans Claude ni Garmin, pour la CI), `--dry-run` / `-DryRun` ou `COACH_DRY_RUN=1` sous PowerShell (affiche les commandes sans les exécuter).

## Mise à jour

Avec l'installateur Windows, un bandeau « Version x.y.z disponible — Mettre à jour » s'affiche au lancement. Tu peux aussi passer par le menu de l'icône près de l'horloge ou par le bouton dans les Réglages. Un clic télécharge le nouvel installateur, vérifie son SHA-256, l'installe en silence et relance l'application. Le dossier de données n'est touché ni par les mises à jour ni par la désinstallation.

Pour tester une mise à jour sur un fork : `COACH_UPDATE_REPO=owner/repo`.

## Commandes

- `coach start [--lan] [--port N] [--no-browser]` : lance l'application sur http://127.0.0.1:8765.
- `coach doctor [--fix] [--offline]` : vérifie l'installation.
- `coach login-garmin` : (re)connexion à Garmin.
- `coach update` : réinstalle la wheel de la dernière release GitHub (installation par terminal).
- `coach parcours-calage FICHIER.gpx …` : compare le D+ calculé par le générateur de parcours au D+ de ta montre, pour régler le lissage de l'altitude (voir « Parcours »).

La commande `coachcloclo` est un alias de `coach`.

## Parcours

Le menu « Parcours » génère des boucles (distance, dénivelé et terrain au choix, départ posé sur la carte) et des trajets A→B à partir d'OpenStreetMap. Chaque proposition passe un contrôle de fiabilité (distance et D+ obtenus, demi-tours, portions réutilisées, passages sans voie carrossable) et s'exporte en GPX.

Les boucles sont construites à partir du relief : l'application repère les côtes autour du départ, puis les enchaîne pour tenir la distance et le D+ demandés, en préférant les chemins agréables. Quand le terrain ne suffit pas :

- une même montée peut être faite deux fois, en redescendant par un autre chemin. La fiche l'indique (« Montée de Chemin d'Abron faite 2 fois ») et ces boucles passent après les autres ;
- si aucune boucle n'atteint le D+, les plus proches sont proposées « Hors tolérance », avec un avis du type « 800 m visés : 640 m au mieux depuis ce départ ». C'est le meilleur résultat trouvé, pas un maximum prouvé.

**Passer par des endroits choisis.** Une fois le départ placé, un clic sur la carte ouvre un menu : « Passer par ici », « Partir d'ici », et « Aller de ce côté » (boucle) ou « Arriver ici » (aller simple). Les points de passage, 10 au plus, s'ajoutent aussi par la recherche de lieu, dans « Passer par ». Toutes les propositions passent par tous les points ; l'application choisit l'ordre. Un point s'accroche au chemin le plus proche relié au départ, à 300 m au plus. Si la distance demandée est trop courte, l'application donne celle qu'il faut (« Il faut au moins 14 km pour passer par tes 3 points ») et un bouton relance la recherche à cette distance. Tes points remplacent les points d'intérêt, qui restent indiqués sur les fiches.

**Partir d'un côté.** « Direction » fait partir la boucle vers l'un des huit points cardinaux : son point le plus éloigné est à 60° au plus de la direction choisie. Si tu poses aussi un point d'un autre côté, c'est le point qui l'emporte.

Les points et la direction ne sont pas gardés d'une visite à l'autre.

**Découvrir les côtes.** Cet onglet relève les montées autour d'un endroit : ton départ, ou un autre centre, choisi par la recherche de lieu, en glissant le repère sur la carte, ou par « Côtes autour d'ici » dans le menu de la carte. Changer de centre ne déplace pas ton départ. Le rayon va de 2 à 10 km (5 par défaut) et la distance affichée est celle du bas de la côte au centre, à vol d'oiseau. « Chercher les côtes » lance le relevé ; les filtres et le tri agissent ensuite aussitôt :

- « Courtes et raides » (150 à 400 m, 8 % et plus), « Longues » (1 km et plus) et « Gros D+ » (100 m et plus) s'ajoutent ;
- « Sans voiture » ne garde que les côtes sans voiture à 80 % au moins ;
- si aucune côte ne répond, les 10 plus gros D+ de la zone sont affichés.

Les couleurs, dans la liste et sur la carte, donnent la pente moyenne. Choisir une côte, dans l'une ou l'autre, ouvre sa fiche avec son profil. « Boucle qui y passe » l'ajoute à « Passer par » : toutes les propositions la montent alors en entier, du bas vers le haut. Une seule côte à la fois ; elle compte parmi les 10 points. Si elle est trop loin pour la distance demandée, l'application donne la distance qu'il faut et propose aussi « Partir du bas de la côte », utile quand tu t'y rends en voiture.

Une seule recherche tourne à la fois : lancer un relevé arrête une génération en cours, et inversement. Les dernières boucles et les dernières côtes trouvées restent affichées quand tu changes d'onglet.

La dernière zone calculée reste en mémoire 15 minutes : relancer une demande au même endroit est plus rapide.

Aucune donnée n'est fournie avec l'application : les cartes (OpenStreetMap, via Overpass) et les altitudes (tuiles Tilezen) d'une zone sont téléchargées à la demande, puis gardées dans le dossier de données, sous `parcours/`. Le premier téléchargement d'une zone peut prendre une à deux minutes ; ensuite elle est relue depuis le disque et fonctionne hors ligne. Une boucle de 10 à 20 km se génère en quelques secondes ; une très grande boucle en ville dense (60 km autour de Vincennes, 440 000 voies) prend environ 40 s et 3,5 Go de mémoire. Le bouton « Vider le cache des zones » supprime ces fichiers. Les cartes affichent la mention « © contributeurs OpenStreetMap », obligatoire d'après la licence ODbL.

### Packs de cartes

Pour ne pas dépendre d'Overpass (souvent saturé), une zone peut être publiée sous forme de pack : un zip des cartes et altitudes d'un carré autour d'une ville. Quand un départ tombe dans la zone d'un pack et que les cartes manquent, l'application télécharge le pack depuis la release GitHub `cartes`, vérifie son empreinte SHA-256 puis l'installe dans son cache ; les données d'un pack ne périment pas. Si GitHub ne répond pas, elle revient à Overpass.

Construire un pack (Overpass est interrogé avec beaucoup de patience ; relancer la commande reprend là où elle s'était arrêtée) :

```
coach parcours-pack nancy --centre 48.6921,6.1844 --rayon-km 15 --sortie dist/cartes
```

La commande écrit `dist/cartes/nancy-AAAA-MM.zip` et `dist/cartes/catalogue.json` (catalogue publié, complété ou mis à jour pour ce lieu). Pour publier, crée (ou modifie) la release au tag `cartes` sur GitHub **en cochant « Set as a pre-release »**, puis joins-y ces deux fichiers (ou `gh release upload cartes dist/cartes/nancy-AAAA-MM.zip dist/cartes/catalogue.json --clobber`). Sans pre-release, elle deviendrait la « latest » lue par les mises à jour et les scripts d'installation, qui ne trouveraient plus l'application. La variable `COACH_UPDATE_REPO` change le dépôt utilisé, comme pour les mises à jour.

Pour vérifier le calcul du dénivelé, exporte des traces GPX réelles depuis Garmin Connect puis lance `coach parcours-calage FICHIER.gpx …` : la commande compare, pour chaque trace, le D+ de la montre au D+ calculé pour plusieurs niveaux de lissage et indique celui qui s'en rapproche le plus.

`coach parcours-eval --relief` compare la génération par le relief à l'ancienne recherche sur des départs autour de Nancy, puis dit si les objectifs fixés sont tenus (40 minutes environ).

## Ce que vérifie `coach doctor`

Python (>= 3.12), bibliothèque `garminconnect`, CLI `claude` installé, connexion Claude valide, tokens Garmin valides, dossier de données accessible en écriture, base cloud joignable (seulement si le stockage cloud est activé), port 8765 libre. `--fix` corrige ce qui peut l'être : installation du CLI Claude, connexion Claude (lance `claude` en interactif ; connecte-toi puis tape `/exit`), connexion Garmin (`coach login-garmin`), création du dossier ; puis il revérifie. En mode clé API, la connexion Claude se règle dans les réglages de l'app. `--offline` saute les vérifications Claude, Garmin et cloud.

## Mode LAN et PIN

Avec la version installée Windows, le réglage « Accès depuis ton téléphone » (Réglages → Application) active l'écoute sur tout le réseau local et permet de définir le PIN (4 à 12 chiffres). Au premier passage, le pare-feu Windows demande une autorisation : coche « Réseaux privés ». Depuis le téléphone, ouvre l'adresse affichée sous ce réglage (`http://<ip>:<port>`). Sans le mode LAN, seule ta machine peut accéder à l'app.

Cet interrupteur n'existe que dans la version installée Windows : sous `coach start`, le mode LAN s'active avec `coach start --lan` (le PIN se définit à l'invite au premier lancement).

Le PC lui-même n'a plus besoin du PIN (y compris avec `coach start --lan`) ; seul le PC peut activer ou désactiver le mode LAN et changer le PIN.

Note : depuis un téléphone, via `http://<ip>:<port>` en http simple (`--lan`), les navigateurs n'installent pas la PWA et n'enregistrent pas le service worker (contexte sécurisé requis). L'application fonctionne quand même dans le navigateur.

## Données et tokens

Dossier de données (surchargeable avec `COACH_HOME`) :

- Windows : `%LOCALAPPDATA%\CoachCloclo\CoachCloclo`
- macOS : `~/Library/Application Support/CoachCloclo`
- Linux : `~/.local/share/CoachCloclo`

Par défaut (mode local), il contient `coach.db` (base SQLite), `settings.json` (réglages, hash du PIN) et `garmin/` (tokens Garmin). Les tokens ne sont jamais envoyés ailleurs que chez Garmin ; ne partage pas ce dossier.

En mode cloud, tes données (séances, plan, historique, état de synchro) vont dans ta base Turso et `coach.db` disparaît du PC. Restent sur chaque PC, jamais envoyés dans le cloud : les tokens Garmin, la connexion Claude et la clé API, le PIN, le réglage LAN, les logs, et l'URL et le jeton Turso eux-mêmes.

## Stockage dans le cloud (Turso)

Option pour retrouver les mêmes données sur plusieurs PC (maison, travail). Elle utilise ta propre base [Turso](https://turso.tech) ; c'est gratuit pour un usage personnel.

### Mise en place

1. Crée un compte sur turso.tech.
2. Crée une base, dans une région proche de toi.
3. Crée un jeton d'accès limité à cette seule base.
4. Dans CoachCloclo, ouvre Réglages → Données → Stockage des données, colle l'URL `libsql://…` et le jeton, puis active le stockage cloud.
5. Sur le 2ᵉ PC, fais pareil avec la même URL et le même jeton : l'app détecte que la base contient déjà des données et te demande de confirmer. Elle adopte alors le cloud : les données de ce 2ᵉ PC ne sont pas envoyées dans le cloud, mais son ancienne base est gardée dans le dossier de données sous le nom `coach.db.bak`.
   Si des séances de ce PC sont déjà sur ta montre, la demande de confirmation l'indique : elles n'en seront pas retirées. Retire d'abord ce plan de la montre si tu n'en veux plus.

### Ce qui se passe

- À l'activation sur une base cloud vide, tes données locales sont copiées dans le cloud. Les fichiers locaux ne sont supprimés qu'après vérification de la copie (même nombre de lignes dans chaque table).
- « Revenir au stockage local » recopie les données du cloud sur ce PC. La base cloud est conservée : tes autres PC continuent de l'utiliser.
- « Effacer mes données du cloud » ramène d'abord ce PC en local (les données sont recopiées ici), puis vide la base cloud. Les autres PC devront eux aussi revenir en local.
- Pour changer de base cloud, reviens d'abord au stockage local, puis active la nouvelle.
- En mode cloud, l'app a besoin du réseau. Si la base est injoignable, elle l'indique ; `coach doctor` vérifie aussi cet accès.
- La synchro Garmin ne tourne que sur un PC à la fois : un autre PC qui essaie affiche « Synchronisation en cours sur un autre PC ».
- Si un PC a une version de l'app trop ancienne pour la base, il demande de mettre à jour CoachCloclo.
- Restent sur chaque PC : tokens Garmin, connexion Claude, clé API, PIN, mode LAN, et le jeton Turso.
- Si un fichier local n'a pas pu être supprimé ou renommé pendant la bascule (fichier bloqué par un antivirus, par exemple), l'app s'en occupe au démarrage suivant en mode cloud. Un `coach.db` resté là n'est jamais supprimé : il est renommé en `coach.db.bak`.
- Une bascule attend que l'app soit au repos : pendant une synchro, un import ou une génération de plan, elle répond « Une opération est en cours, réessaie dans un instant. »

### Si la base cloud a disparu

Si la base Turso est définitivement perdue (supprimée, compte fermé), « Revenir au stockage local » ne peut plus rien recopier. Pour repartir en local à la main :

1. Ferme CoachCloclo.
2. Dans `settings.json` du dossier de données (voir « Données et tokens »), remplace `"storage_mode": "turso"` par `"storage_mode": "local"`.
3. Relance CoachCloclo : il repart sur `coach.db`, ou sur une base vide s'il n'y en a pas (le cas normal en mode cloud).

Les données du cloud sont alors perdues pour ce PC. Si ce PC avait adopté le cloud, son ancienne base est dans `coach.db.bak` : renomme-la en `coach.db` (app fermée) pour la retrouver, telle qu'elle était avant l'adoption.

## Version mobile

Une appli mobile en lecture seule, installable sur l'écran d'accueil du téléphone : <https://romigour.github.io/CoachCloclo/app/>. Elle lit ta base Turso, donc le stockage cloud doit déjà être activé sur l'appli de bureau (voir [Stockage dans le cloud](#stockage-dans-le-cloud-turso)). Différence avec le [mode LAN](#mode-lan-et-pin) : le LAN exige le PC allumé et le téléphone sur le même réseau, avec toutes les fonctions ; la version mobile marche partout, en lecture seule, via Turso.

- Au premier lancement, elle demande seulement l'URL et le jeton Turso, enregistrés sur le téléphone. L'écran « Connexion » permet de les modifier ou de les effacer.
- Crée un jeton en lecture seule : `turso db tokens create <base> --read-only`.
- Tu peux consulter Aujourd'hui (la séance du jour), Plan (la semaine, imprévus visibles) et Statistiques. Aucune action ne crée, modifie ou supprime quoi que ce soit.
- Si elle affiche « Mets à jour l'appli de bureau puis relance-la une fois », installe la dernière version de l'appli de bureau et relance-la.

Elle est publiée par le workflow `pages.yml`, construite depuis le dernier tag `v*`. Deux réglages à faire une seule fois dans le dépôt GitHub :

1. Settings → Pages → Source : « GitHub Actions ».
2. Settings → Environments → `github-pages` → Deployment branches and tags → ajouter une règle autorisant les tags `v*` (par défaut, seule la branche par défaut peut déployer, ce qui bloque les déploiements sur tag).

## Usage de Claude

L'application appelle **ton propre CLI Claude Code** avec **ton propre abonnement**. C'est prévu pour un usage personnel : vérifie les conditions d'utilisation d'Anthropic pour ton cas. Alternative : renseigner une clé API Anthropic dans les réglages de l'app.

## Données réelles à vérifier

À confirmer lors de la première utilisation réelle :

- `tests/fixtures/garmin/*.json` sont **synthétiques** : à remplacer par des réponses réelles (par ex. via `get_workout_by_id`) ou à valider avec les tests live.
- L'unité de la vitesse seuil renvoyée par Garmin (m/s supposé).
- La clé d'identifiant des séances planifiées (schedule id).

Tests live : `uv run pytest -m live` (lecture seule). Les tests qui écrivent sur Garmin exigent en plus `COACH_LIVE_WRITE=1`.

## Développement

```
cd web && npm ci && npm test && npm run build   # produit coach/web_dist/
uv run pytest
uv build                                        # la wheel embarque coach/web_dist/
```

## Publier une version

Les installeurs récupèrent la dernière release GitHub (wheel et installateur Windows). Pour en publier une, mets à jour `version` dans `pyproject.toml`, puis pousse un tag qui vaut `v` + cette version :

```bash
git tag v0.2.0
git push origin v0.2.0
```

Le workflow `release.yml` a trois jobs : `build` (compile le front et construit la wheel), `windows` (construit `CoachCloclo-Setup-<v>.exe` et son `.sha256`) et `publish` (attache le tout à la release). Un déclenchement manuel (`workflow_dispatch`) construit l'installateur sans rien publier : il est disponible dans l'artefact `installer`.
