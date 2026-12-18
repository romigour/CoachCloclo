# Page Parcours : génération par le relief, points de passage, direction et côtes

Date : 2026-12-15
Statut : approuvé par l'athlète le 2026-12-16 ; ajusté ensuite en 4, 5.2 et 5.9 d'après de nouvelles mesures
Maquettes (privées, version A) : <https://claude.ai/artifact/2xwyqLTHaFCnhdmxauo9hv>

« Mon choix » signale une décision du rédacteur, que l'athlète n'a pas prise lui-même et peut corriger.

## 1. Intention

La page Parcours génère aujourd'hui des boucles à partir d'un départ, d'une distance et d'un D+. Deux manques :

- **Le D+ demandé n'est pas tenu.** Pour 20 km et 600 m de D+, l'athlète n'obtient qu'une proposition, hors
  tolérance, alors que le terrain permet mieux.
- **On ne peut pas dire où aller** (points de passage, direction), ni **trouver une côte** pour une séance.

L'athlète veut que la recherche parte du relief : repérer d'abord les zones à fort D+, garder celles qui respectent
ses critères (chemins, forêt, sans voiture), puis les rejoindre au plus vite.

### Pourquoi la recherche actuelle échoue

Mesuré sur trois départs autour de Nancy, cartes en cache. Les boucles sont construites sur 2 ou 3 points posés sur
un cercle : rien ne les attire vers les côtes. À 20 km et 600 m, 0 boucle conforme, même avec 45 s au lieu de 10.
Les contraintes récentes ne sont **pas** en cause : retirer sans voiture, attrait et coupe des raquettes ne change
presque rien, et aucun candidat n'est rejeté par les règles de fiabilité.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs**

1. Boucles qui atteignent le D+ demandé quand le terrain le permet ; sinon, l'annonce du meilleur D+ trouvé.
2. Points de passage obligatoires, posés à l'avance : toutes les propositions y passent.
3. Direction : la boucle part du côté choisi.
4. « Découvrir les côtes » : toutes les côtes autour d'un point, avec filtres.
5. « Séance de côtes » : un parcours complet (aller, répétitions, retour), saisi ou venu d'une séance du plan.

Découvrir et Séance sont **deux fonctionnalités distinctes** (décision de l'athlète).

**Non-objectifs**

- Application mobile : la page Parcours n'y existe pas (lecture seule).
- Viser une distance ou un D+ en aller simple ; direction en aller simple.
- Déplacer un tracé à la main, enregistrer des côtes ou des parcours favoris.
- Allonger l'approche d'une séance pour remplir l'échauffement prévu (voir 6.4).

**Anti-objectifs**

- Une boucle qui tient le D+ par des allers-retours absurdes ou des reprises cachées.
- Une page plus lente : la recherche vise 10 s comme aujourd'hui, et s'arrête à 12 s dans tous les cas (mon choix).
- Un formulaire qui demande plus de réglages pour un besoin simple : points et direction sont facultatifs, et une
  demande sans eux se fait exactement comme aujourd'hui.

## 3. Approches

| Approche | Avantages | Inconvénients |
|---|---|---|
| **A. Relevé des côtes partagé (retenue par l'athlète)** : repérer les côtes et les meilleures liaisons entre elles, puis enchaîner | Le relief guide la recherche ; le même relevé sert aux trois onglets | Recherche des boucles en grande partie réécrite |
| B. Recherche actuelle, avec des côtes imposées comme points de passage | Moins de code | Distance et D+ ajustés par essais ; un premier essai dans cet esprit manquait souvent la distance |
| C. Moteur d'itinéraires externe | Très rapide | Programme à installer et à maintenir ; ne choisit pas les côtes |

Organisation de la page : trois versions maquettées, **A (un panneau, trois onglets) avec le menu au clic sur la
carte de la version B** retenue par l'athlète.

## 4. Vérifié par un prototype jetable

Mesures sur le poste de l'athlète (Python pur, sans nouvelle dépendance), départs `centre` (48.6936, 6.1834),
`villers` (48.6660, 6.1300) et `maxeville` (48.7130, 6.1600), « Sans voiture » coché, 70 à 90 côtes retenues.
L'option « point d'intérêt » est décochée, sauf dans la dernière ligne.

| Demande | Recherche actuelle | Prototype |
|---|---|---|
| 20 km / 600 m, Maxéville | 0 conforme | 8 à 10 conformes, 510 à 617 m |
| 20 km / 600 m, Villers | 0 | 5 ou 6, 510 à 605 m |
| 20 km / 600 m, centre | 0 | 0 ou 1 selon les réglages (531 m) |
| 20 km / 800 m, Maxéville | – | 3, 683 à 696 m |
| 20 km / 400 m, Maxéville / Villers / centre | 1 / 3 / 0 | 10 / 10 / 3 |
| 21 km plat, Maxéville | 258 à 310 m de D+, 10 s | 134 à 194 m, 6,7 s |
| 12 km plat, centre | 52 à 126 m, 10 s | 45 à 58 m, 4,9 s |
| 30 km / 800 m, Maxéville et Villers | – | 8 et 6 conformes, 8 à 10 s |
| 42 km / 1 200 m, Maxéville et Villers | – | 2 et 2 conformes, 7 à 9 s |
| 1 à 3 points de passage, 20 km / 600 m, Maxéville | – | 6 / 5 / 2 conformes, 7 s |
| Direction, 20 km / 400 m, Villers | – | nord 5, est 3, sud 8, ouest 8 |
| Boucles à point d'intérêt, 12 cas (plat 8, 12, 21 km ; 20 km / 400 m) | 32 au total | 34 au total, 5 à 13 s |

Temps : relevé des côtes 0,3 à 0,7 s ; liaisons 2 à 6 s selon le nombre de points ; enchaînement et contrôle
1 à 4 s.

Enseignements à conserver :

- **Les extrémités des côtes doivent être des points de l'enchaînement**, et la montée elle-même une liaison imposée.
  Avec les seuls sommets et creux du terrain, Villers plafonne à 488 m ; avec les côtes, il dépasse 600 m.
- **Les chemins des liaisons sont gardés en mémoire** et non recalculés : le candidat contrôlé a exactement la
  distance prévue. C'est ce qui fait passer la recherche de 20-30 s à moins de 10 s.
- **Les allers-retours au raccord de deux liaisons et les reprises se comptent pendant l'enchaînement**, pas après.
- **Trois demandes courtes étaient moins bien servies qu'aujourd'hui** par le premier prototype. Corrigé pendant l'écriture
  du plan (2026-12-16) en ajoutant des points ordinaires aux sommets et aux creux, et en comptant mieux les reprises :
  depuis Maxéville, 6 km / 100 m (4 conformes, 2 aujourd'hui) et 10 km / 250 m (4, comme aujourd'hui) ; au centre, 8 km
  plat (8, 5 aujourd'hui). Le filet de sécurité (5.5) reste en place.
- Refaire une montée n'apporte que 20 à 90 m de D+ : c'est bien un dernier recours.
- **La zone chargée aujourd'hui suffit** pour une boucle simple. À 20 km / 600 m, se limiter strictement au carré
  demandé (±5 km) donne 6 / 1 / 8 conformes (Villers, centre, Maxéville), l'élargir à ±8 km donne 5 / 0 / 8.
- **Le centre de Nancy reste difficile** à 600 m : 0 ou 1 boucle selon les réglages.

Non mesuré : une côte imposée, les points de passage en aller simple, Brest, les très grandes villes.

## 5. Moteur

### 5.1 Relevé des côtes (`coach/parcours/climbs.py`, nouveau)

`detect_climbs(graph) -> list[Climb]`, fonction pure sur le graphe.

- Une côte est une suite de tronçons qui montent, prolongée dans les deux sens depuis les tronçons les plus montants,
  en préférant la même rue et les voies sans voiture. Un court replat (< 40 m) ne la coupe pas. Les bouts trop plats
  (< 3 %) sont retirés. Les sens uniques piétons sont respectés.
- Gardée si elle fait au moins 100 m à 4 % ou plus. Écartée si plus de la moitié est déjà dans une autre côte.
- `Climb` : nœuds du bas et du haut, pas (`Step`), longueur, D+, pente moyenne, part sans voiture, part de forêt, nom.
- **Nom** : le nom de voie le plus long sur la côte ; sinon « Près de <voie> », voie nommée la plus proche à 300 m au
  plus ; sinon « Côte de 450 m ». Deux côtes de même nom dans une liste : « (1) », « (2) » par distance au départ.
- Les altitudes sont lissées : sous 150 m de long, la pente est peu fiable. Ces côtes servent à la génération mais ne
  sont **pas** montrées dans Découvrir ni proposées en séance.

### 5.2 Points et liaisons

- **Points** (au plus 180, mon choix) : le départ, les points de passage, le bas et le haut des 70 meilleures côtes,
  40 à 80 points ordinaires bien notés (davantage quand le D+ demandé est faible), puis des sommets et des creux du
  terrain pour compléter. Distance au départ ≤ 0,4 × la distance demandée.
- **Meilleures côtes** : D+ d'au moins 30 m, classées par D+ puis pente, sans deux côtes quasi identiques. Avec
  « Sans voiture », 70 % au moins de la côte est sans voiture.
- En **Plat**, les points sont les nœuds les mieux notés (`node_scores`) d'une grille régulière, sans côtes, et le
  coût des liaisons pénalise le relief comme aujourd'hui.
- **Liaisons** : depuis chaque point, les meilleurs chemins vers les points voisins, avec le coût actuel (classe,
  attrait, forêt), longueur limitée à 0,35 × la distance (entre 2,5 et 9 km). On garde longueur, D+, coût et chemin.
- **Rejoindre vite le terrain** (demande de l'athlète) : la liaison du départ à la première côte et celle du retour
  peuvent aussi emprunter le chemin le plus court en profil « doux » (routes calmes admises), même moins joli. Les deux
  variantes sont gardées ; la seconde n'est utilisée que si elle fait gagner au moins 15 % de longueur (mon choix).
  Les règles de fiabilité (voies interdites) restent les mêmes.

### 5.3 Enchaînement

Construction de proche en proche de suites de points, en gardant à chaque pas les quelques milliers les plus
prometteuses :

- **Cible** : proche du rythme de montée voulu (D+ / distance). **Max** : le plus de D+ par km. **Plat** : le moins.
  À égalité, le coût au km départage, donc les chemins agréables.
- Une suite est abandonnée si elle ne peut plus revenir dans la distance, ou si elle dépasse la reprise admise.
- Variété : une part limitée de suites par début de parcours, et aucune proposition ne partage plus de la moitié de
  sa longueur avec une autre (règle actuelle).
- Les suites qui tombent dans la distance et le D+ sont assemblées puis passent par `check` : il reste le
  seul juge de la conformité (distance ±5 %, D+ ±15 % ou ±30 m, reprise ≤ 10 %). Seules exceptions nouvelles : les
  montées refaites (5.5) et l'accès aux points imposés (5.6).
- Classement et choix des 5 : `rank` et `_select`, inchangés, sauf pour les montées refaites (5.5).

Le D+ mesuré par `check` vaut environ 0,93 × la somme des tronçons : ce rapport corrige la cible, puis il est réajusté
sur les premiers candidats contrôlés.

### 5.4 Point d'intérêt

L'option, cochée par défaut, garde son comportement visible : des boucles passent par un point d'intérêt et prennent
les places d'abord. Les objectifs candidats (`objective_candidates`, `diverse_order`) deviennent des points facultatifs
de l'enchaînement. La moitié des suites est réservée à celles qui en contiennent un, avec une part limitée par objectif
pour en proposer plusieurs différents. L'aller-retour de 300 m admis aujourd'hui pour atteindre l'objectif reste admis.

Mesuré sur 12 cas : plus de boucles à objectif qu'aujourd'hui dans 4 cas, autant dans 5, moins dans 3. La phase actuelle
des objectifs n'est donc pas gardée. Le prototype prend alors jusqu'à 13 s, parce qu'il contrôle beaucoup de boucles
semblables : les écarter plus tôt est **le premier réglage à faire** pour tenir les 12 s.

Avec les autres réglages (mon choix) :

- **Direction** : les objectifs sont cherchés de ce côté seulement.
- **Points de passage ou côte imposée** : l'option est grisée, avec « Tes points de passage remplacent les points
  d'intérêt ». Ceux qui sont sur le chemin restent indiqués sur la fiche.

### 5.5 Quand il n'y a pas assez de boucles

Dans l'ordre, tant qu'il y a moins de 3 boucles conformes et qu'il reste du temps :

1. **Recherche actuelle en secours** (cercle), seulement sans point de passage, côte imposée ni direction, qu'elle
   ignore. Elle laisse 2 s à l'étape suivante.
2. **Refaire une montée** (« en dernier recours », décision de l'athlète ; Cible et Max seulement). On remonte une côte
   déjà montée après être redescendu **par un autre chemin** (au plus 35 % en commun). Une même côte est montée 2 fois
   au plus, plusieurs côtes peuvent l'être. La reprise admise passe à 25 % pour ces boucles. La fiche indique
   « Montée de Chemin d'Abron faite 2 fois ».
3. **Au mieux** : en Cible, les boucles les plus proches du D+ voulu, jusqu'à 3, marquées « Hors tolérance ».

Ces étapes complètent les boucles déjà trouvées, elles ne les remplacent pas. L'ordre d'affichage suit le même
principe : d'abord les boucles conformes sans montée refaite, puis celles avec, puis les hors tolérance.

Message au-dessus des propositions quand aucune n'est conforme à cause du D+ :
« 800 m visés : 640 m au mieux depuis ce départ ». Le chiffre est le meilleur D+ réellement contrôlé dans la distance :
le meilleur trouvé, pas un maximum prouvé.
En Cible avec au moins une boucle conforme, aucun message.

### 5.6 Points de passage

- Posés à l'avance, de 1 à 10 (l'athlète en veut « autant qu'on veut » ; 10 est mon plafond). Chaque point s'accroche
  au chemin le plus proche, à 300 m au plus ; sinon : « Aucun chemin praticable près du point 2 ».
- **L'ordre est choisi par l'application** : l'enchaînement explore tous les ordres qui tiennent dans la distance ; le
  tour le plus court et le secours essaient les 3 ordres les plus courts (calcul exact sur les distances réelles entre
  points).
- **Aller-retour** : admis pour atteindre un point quand il n'y a pas d'autre accès (cul-de-sac, quelle que soit sa
  longueur), ou sur 300 m au plus dans chaque sens, comme pour un point d'intérêt. Cette portion compte dans « Repris »
  sur la fiche mais ne fait pas rejeter la boucle. `check` reçoit donc la liste des points imposés. Partout ailleurs, la
  règle des 10 % s'applique.
- **Distance trop courte** : avant la recherche, on calcule la boucle la plus courte **que le contrôle accepterait** :
  meilleur ordre, toutes les liaisons cherchées ensemble, un tronçon repris coûtant de plus en plus cher, sauf les
  aller-retours admis ci-dessus. C'est une estimation, trop longue de 4 % au pire sur les essais. Si elle dépasse la
  distance demandée de plus de 10 %, pas de recherche ; entre 5 et 10 %, la recherche est tentée, et la distance n'est
  annoncée que si elle ne donne rien : « Il faut au moins 14 km pour passer
  par tes 3 points » et un bouton « Passer à 14 km ». Arrondi au km supérieur si cette boucle y tient à ±5 %, sinon au
  dixième : mesuré, 4,6 km annoncés « 5 km » ne donnaient aucune boucle. Au-delà de 60 km, pas de bouton :
  « Ces points sont trop loin de ton départ pour une boucle ».
- En **aller simple**, les points sont acceptés aussi, entre le départ et l'arrivée, dans le meilleur ordre. La règle des
  10 % y remplace l'interdiction de toute reprise, qui faisait tout rejeter pour quelques mètres à un carrefour.
- **Secours** (mesuré le 2026-12-16) : près de la distance minimale, l'enchaînement ne trouve presque rien. Un tour par
  les points, dosé entre le plus court et le plus agréable, puis allongé d'un point libre, prend alors le relais.
- **Variété** : à partir de 3 points, deux propositions peuvent partager 70 % de leur longueur au lieu de 50 %.

### 5.7 Direction

- Huit directions, ou « Peu importe » (par défaut). Combinable avec distance, D+, préférences et points.
- Au-delà de 6 % de la distance autour du départ, les points de l'enchaînement sont pris à ±60° de la direction.
  Les points de passage de l'athlète échappent à ce filtre.
- Aucun résultat : « Aucune boucle de 20 km avec 600 m de D+ vers l'est ; essaie une autre direction ou un D+ plus
  bas ».

### 5.8 Zone chargée

`request_bbox` (et son miroir `loopZone` dans le front) s'élargit :

- boucle simple : inchangée (voir les mesures, section 4) ;
- points de passage : rectangle qui contient départ et points, plus 2 km de marge, réuni à l'emprise actuelle ;
- direction : emprise actuelle prolongée de ce côté jusqu'à 0,4 × la distance ;
- côte imposée : son bas et son haut sont traités comme deux points de passage ;
- relevé des côtes : le rayon demandé plus 2 km de marge autour du centre, pour qu'une côte qui part du bord soit suivie
  jusqu'à son sommet (précisé le 2026-12-17).

Avant tout téléchargement, on compare la distance demandée au plus court tour à vol d'oiseau par le départ et les points.
S'il est déjà trop long, la recherche ne part pas : « Le point 2 est trop loin : il faut plus de 24 km ». C'est un
minimum théorique, donc sans bouton.

### 5.9 Zone gardée en mémoire

Construire le graphe prend 2 à 5 s. Le dernier graphe construit est gardé (un seul, et seulement sous 100 000 nœuds),
et réutilisé si son emprise contient celle de la demande. Passer de « Découvrir » à « Boucle qui y passe » ne
reconstruit donc rien. Il occupe environ 5 Ko par nœud (320 à 380 Mo pour Nancy) : il est rendu après 15 minutes sans
génération. Au-delà de 100 000 nœuds, rien n'est gardé (mesuré le 2026-12-16 ; la limite était de 200 000).

- Accrocher un point (`snap`) scinde des tronçons : un calcul **prend** le graphe (il n'est plus disponible) et le
  **rend** à la fin. Un calcul annulé encore en cours ne peut donc pas partager un graphe avec le suivant.
- Le relevé des côtes est refait après les accroches (moins d'une seconde) : il n'est pas mémorisé.
- « Vider le cache des zones » et toute opération sur les packs oublient aussi ce graphe.

## 6. Écrans

Les maquettes font foi pour la disposition ; leurs chiffres sont des exemples. Trois sont dépassés ou faux : l'avis
« 547 m au mieux » (le moteur fait mieux depuis), les répétitions de 330 m (plutôt 200 m, voir 6.4) et le rayon
maximal de 15 km (10 km, voir 6.3).

### 6.1 Page et onglets

- Trois onglets : **Créer un parcours** (`#/parcours`), **Découvrir les côtes** (`#/parcours/cotes`), **Séance de
  côtes** (`#/parcours/seance`). Le bouton Précédent du navigateur les parcourt.
- Le départ est commun aux trois et mémorisé comme aujourd'hui. Une même carte sert aux trois onglets.
- Chaque onglet garde son dernier résultat : chercher des côtes n'efface pas les boucles trouvées, et leurs boutons
  GPX et montre marchent encore au retour.
- Une seule recherche à la fois : en lancer une annule celle en cours, comme aujourd'hui.

### 6.2 Créer un parcours

Ajouts au formulaire actuel : « Passer par » (liste numérotée, retirer, ajouter par recherche de lieu ou clic) et
« Direction » (rose des vents, « Peu importe »). Sur la carte : repères numérotés et secteur de direction en pointillé.

**Menu au clic sur la carte**, une fois le départ placé :

| Action | Effet |
|---|---|
| Passer par ici | Ajoute un point de passage |
| Partir d'ici | Déplace le départ |
| Arriver ici (aller simple) | Place l'arrivée |
| Aller de ce côté (boucle) | Choisit la direction la plus proche parmi les huit |
| Côtes autour d'ici | Ouvre Découvrir, centré sur ce point |

- Sans départ, le premier clic place le départ directement ; en aller simple, le deuxième place l'arrivée. Le menu
  n'apparaît qu'ensuite.
- Échap ou un clic ailleurs ferme le menu. Il est utilisable au clavier une fois ouvert, et chaque action a un
  équivalent dans le panneau.
- Les points et la direction ne sont pas mémorisés d'une visite à l'autre. Le résumé de la demande les mentionne
  (« Boucle de 20 km · D+ 600 m visés · vers le nord-ouest · 2 points »).
- Fiche de proposition : ajout de la ligne « Montée de … faite 2 fois ». Le profil colore les montées principales
  avec leur D+.

### 6.3 Découvrir les côtes

- **Centre** : le départ par défaut ; modifiable (recherche, cercle déplacé sur la carte) **sans** changer le départ.
- **Rayon** : 2 à 10 km, 5 par défaut. La distance d'une côte est celle de son bas au centre, à vol d'oiseau.
- **La recherche se lance** par un bouton « Chercher les côtes » quand le centre ou le rayon change, car la zone peut
  être à télécharger. Les filtres et le tri agissent aussitôt, sans nouvelle recherche.
- **Filtres** : « Courtes et raides » (150 à 400 m, ≥ 8 %), « Longues » (≥ 1 km), « Gros D+ » (≥ 100 m) ; plusieurs
  cochés s'ajoutent. « Sans voiture » (≥ 80 %) restreint. Par défaut : « Gros D+ » et « Sans voiture ».
- **Tri** : les plus proches (par défaut), les plus raides, les plus longues, le plus de D+.
- **Liste et carte** montrent les mêmes côtes, colorées selon la pente (4-6, 6-9, 9-12, > 12 %) ; la liste affiche les
  50 premières, puis « Afficher plus ». Cliquer une côte sur la carte ou dans la liste la choisit.
- **Côte choisie** : nom, longueur, D+, pente moyenne, part sans voiture, profil, et deux actions :
  - **Séance de côtes ici** ouvre l'onglet Séance avec cette côte ;
  - **Boucle qui y passe** ouvre Créer avec cette côte imposée, **montée dans le bon sens**. Elle apparaît dans
    « Passer par » (« Côte : Sentier du Goulot ») et compte comme un point de passage. Une seule à la fois.
- **Côte trop loin du départ** pour la distance ou pour 60 km : le message de distance minimale (5.6) ajoute un bouton
  « Partir du bas de la côte », utile quand on s'y rend en voiture. Même bouton dans l'onglet Séance si l'approche
  dépasse 5 km.
- Aucune côte avec ces filtres : « Aucune côte de ce type à 5 km ; voici les plus hautes », puis les 10 côtes au plus
  fort D+.

### 6.4 Séance de côtes

**Réglages** : départ, nombre de répétitions (2 à 30), effort en durée ou en distance, allure sur le plat,
« Sans voiture » (coché par défaut ; ajouté à la maquette).

**Deux temps**, comme sur la maquette : « Chercher les côtes » donne la liste, avec la longueur d'approche par les
chemins et le total estimé de chaque côte, la première étant choisie ; « Créer la séance » trace le parcours de la côte
choisie. En choisir une autre puis recréer ne recharge pas la carte (5.9).

- **Longueur d'une répétition** : la distance donnée, ou durée ÷ (allure sur le plat × `grade_multiplier(pente)`),
  la formule déjà utilisée pour le Jour J. Elle dépend donc de la côte : à 4:30/km, 1 min 30 fait environ 220 m à 8 %
  et 200 m à 10,5 %.
- **Allure sur le plat** : milieu de la zone d'allure de l'étape, une zone cardiaque étant convertie comme dans le volume
  de la semaine (Z4 → seuil, Z5 → VMA) ; VMA sans zone. **Jamais l'allure moyenne des sorties trail**, qui contient déjà
  les montées : la pente serait comptée deux fois. Affichée et modifiable ; champ obligatoire sans zones connues.
- **Côtes proposées** : pente de 5 à 15 %, au moins aussi longues qu'une répétition, sans voiture à 80 % si l'option
  est cochée. Les 5 premières, celles dont l'approche est la plus proche de l'échauffement prévu d'abord (2 km sans
  séance du plan).
- **Côte imposée depuis Découvrir** : acceptée quelle que soit sa pente. Si elle est plus courte qu'une répétition :
  « Cette côte fait 180 m, il en faut 220 », avec un bouton qui raccourcit l'effort à la longueur de la côte.
- **Parcours** : aller jusqu'au bas de la côte par le meilleur chemin ; N fois la montée puis la descente **par le même
  chemin** ; retour par un chemin différent si possible. Le GPX contient toutes les répétitions, avec deux points
  remarquables : « Bas de la côte » et « Demi-tour ».
- **Contrôle** propre à la séance : aucune voie interdite, trace continue. Les règles de reprise et de demi-tour des
  boucles ne s'appliquent pas.
- **Affichage** : total en km et D+, déroulé (échauffement, montées, retour), carte, GPX, envoi sur la montre.
  Si l'approche est plus courte que l'échauffement prévu de plus de 300 m : « Approche de 1,2 km : ajoute environ 5 min
  pour finir l'échauffement ».
- Aucune côte assez longue à 5 km : « Aucune côte de 330 m à 5 km ; la plus longue fait 280 m » et un bouton pour
  passer à cette longueur.

**Depuis le plan** : pour une séance de type « côtes » qui contient un bloc répété, « Générer un parcours » ouvre
l'onglet Séance prérempli (répétitions, effort, allure, échauffement) avec un bandeau « Séance de jeudi · Côtes » et
une croix pour s'en détacher. Avec plusieurs blocs répétés, celui qui a le plus d'effort est pris et le bandeau le dit.
Les autres séances s'ouvrent comme aujourd'hui dans Créer.

## 7. Service et API

- `RouteRequest` gagne `via: list[LatLon]` (0 à 10), `direction` (`n`, `ne`, `e`, `se`, `s`, `so`, `o`, `no` ou nul ;
  boucle seulement) et `climb: ClimbRef | None`. Une demande sans ces champs reste valide et donne une boucle simple.
- `ClimbRef` : coordonnées du bas et du haut, et longueur en mètres. Le serveur retrouve la côte du relevé dont les deux
  bouts sont à moins de 50 m ; s'il y en a plusieurs, la plus proche en bouts et en longueur (deux montées partagent
  souvent leurs deux bouts ; longueur ajoutée le 2026-12-17) ; sinon « Cette côte n'a pas été retrouvée ». Les
  identifiants de tronçons ne sortent jamais du serveur.
- `RouteProposal` gagne `repeated_climbs: list[{name, times}]`. `RouteResult` gagne `min_distance_km`, rempli quand la
  distance est trop courte pour les points, et `too_far`, vrai quand un point ou la côte est trop loin : l'écran propose
  alors « Partir du bas de la côte », même sans distance minimale chiffrée.
- Deux nouvelles demandes, lancées et suivies comme une génération (même moteur de tâches, mêmes étapes) :
  - `POST /api/parcours/climbs` : centre, rayon → côtes (nom, longueur, D+, pente, parts, distance, tracé simplifié,
    profil) ;
  - `POST /api/parcours/hills` : départ, répétitions, effort, allure, échauffement, sans voiture. **Sans côte** : les
    côtes proposées, avec approche et total estimé. **Avec une côte** (`ClimbRef`) : le parcours complet.
- `GET /api/parcours/jobs/{id}`, le GPX et l'envoi à la montre servent aux trois. `ParcoursRunner` garde le dernier
  résultat **par type de demande**, au lieu du dernier tout court.
- Étapes affichées : zone, graphe, puis « Recherche des parcours », « Relevé des côtes » ou « Tracé de la séance ».

## 8. Livraisons

Quatre livraisons, chacune utilisable seule et publiée à part :

1. **Génération par le relief** (5.1 à 5.5, 5.9) : aucun nouvel écran, sauf le message « au mieux » et la ligne
   « Montée … faite 2 fois ».
2. **Points de passage et direction** (5.6 à 5.8, 6.2) : menu au clic, formulaire.
3. **Découvrir les côtes** (6.3) : onglets, relevé, « Boucle qui y passe ».
4. **Séance de côtes** (6.4) : onglet, lien depuis le plan et depuis Découvrir.

Chaque livraison met à jour la partie « Parcours » du README. Le guide illustré est repris à la fin de la quatrième.

## 9. Vérification

**Commande d'évaluation** (`coach/parcours/evaluation.py`) étendue avec les trois départs de la section 4, cartes en
cache, sur le poste de l'athlète. Chaque cas est passé avec et sans l'option « point d'intérêt ».

**Bloquants** : si l'un manque après réglage, la livraison 1 n'est pas publiée et l'athlète décide.

| Cas | Attendu |
|---|---|
| 20 km / 600 m | Maxéville ≥ 5 conformes, Villers ≥ 3 |
| Tous les cas ci-dessous et ci-dessus | pas moins de conformes que la recherche actuelle, à une près |
| Boucles à point d'intérêt, total des cas | pas moins qu'aujourd'hui |
| Temps après la construction du graphe | ≤ 12 s |

**Visés** : un manque est signalé à l'athlète, sans bloquer.

| Cas | Attendu |
|---|---|
| 20 km / 600 m, centre | ≥ 1 conforme, ou l'avis « au mieux » avec 500 m ou plus |
| 20 km / 400 m, trois départs | ≥ 3 conformes |
| Plat 8, 12 et 21 km, trois départs | ≥ 3 conformes ; D+ médian ≤ celui de la recherche actuelle |
| 6 km / 100 m et 10 km / 250 m, Maxéville | ≥ 3 conformes |
| Temps habituel | ≤ 10 s |

Ces chiffres dépendent des cartes du jour : ce ne sont pas des tests automatiques. Le partage entre bloquants et visés
est mon choix.

**Tests automatiques**, sur de petits graphes fabriqués (`tests/parcours/factories.py`), à graine fixe :

- côtes : montée simple, replat court, sens unique, doublons, noms ;
- enchaînement : préfère deux côtes à un détour plat ; respecte distance et reprise ; résultat identique à graine égale ;
- montée refaite : seulement après le secours, par une autre descente, comptée, nommée et affichée après les autres ;
- points : tous visités, quel que soit l'ordre de saisie ; cul-de-sac admis ; relancer à la distance minimale annoncée
  donne bien une boucle ;
- direction : le point le plus éloigné de la boucle est à ±60° ;
- zone gardée : deux calculs ne partagent jamais le même graphe ; résultats gardés par type ;
- séance : longueur selon la pente, allure trail jamais utilisée, total, nombre de montées, retour différent, points
  remarquables ;
- front : menu au clic, onglets et adresses, filtres, préremplissage depuis une séance de côtes.

## 10. Risques

- **Grandes villes** : en ville dense, les liaisons prendront plus de temps. Le nombre de points baisse si le budget
  est menacé, et l'annulation est consultée pendant tous les calculs longs.
- **D+ de la trace** : il reste celui du calcul actuel, lissé. Cette conception ne change pas sa justesse.
- **Répétitions sur la montre** : un parcours qui repasse 8 fois au même endroit peut troubler le guidage. À essayer
  une fois en vrai, avec l'accord de l'athlète, avant de publier la livraison 4. Si c'est gênant, envoyer seulement
  l'aller et le retour, sans toucher au GPX.

## 11. Laissé au constructeur

- Valeurs de réglage des sections 5.1 à 5.4, tant que les critères bloquants de la section 9 sont tenus.
- Découpage en fichiers du moteur et des composants ; noms internes.
- Sort de la recherche en cercle : la retirer plus tard si l'évaluation montre qu'elle ne sert plus.
- Rendu exact du menu, de la rose des vents et du cercle déplaçable, dans le style actuel de la page.
