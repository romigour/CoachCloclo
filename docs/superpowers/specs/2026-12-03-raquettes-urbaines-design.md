# Boucles sans petites raquettes urbaines

Date : 2026-12-03
Statut : design validé (petit changement)

## Intention

Sur une boucle générée, le tracé fait parfois un petit crochet sans intérêt. Exemple observé à Nancy :
il monte rue S. Kricq, fait le tour du parking de la Cité Administrative et redescend par la même
rue. Ces raquettes (on part d'un point, on tourne, on revient au même point) font du remplissage
**en ville**. **En forêt**, elles peuvent servir à tenir la distance ou le D+ : on les garde.

Ce crochet a deux causes :
- un point de passage s'accroche au nœud le plus proche (`_nearest_node`), même au fond d'un
  parking ;
- le nettoyage de `_build` retire seulement les allers-retours stricts (même arête, sens opposé),
  pas une raquette.

## Objectifs / non-objectifs / anti-objectifs

- **Objectif** : plus aucune raquette courte hors forêt dans les boucles proposées.
- **Non-objectif** : les itinéraires A→B (on n'y touche pas) ; les grandes boucles urbaines voulues.
- **Anti-objectif** : perdre des propositions conformes. La distance doit rester tenue grâce à
  l'ajustement du rayon, et le nombre de boucles proposées ne doit pas baisser sensiblement.

## Approches envisagées

| | Approche | Verdict |
|---|---|---|
| A | Couper les raquettes courtes hors forêt pendant la construction de la boucle | **Retenue** : couvre tous les crochets urbains |
| B | Ne plus accrocher les points de passage sur un parking ou une voie privée d'accès | **Retenue en partie** : agit sur la cause du cas observé |
| C | Pénaliser ou rejeter au contrôle (`check`) | Écartée : ne corrige rien, jette des propositions |

L'utilisateur a choisi A + B partiel.

## Conception

### A. Coupe des raquettes (`search.py`, `_LoopSearch._build`)

Une fois le chemin assemblé (pile `stack`, déjà débarrassée des allers-retours stricts), on le
parcourt en notant, pour chaque nœud, la position où on y passe. Si le chemin **revient sur un nœud
déjà visité**, le morceau entre les deux passages forme une raquette. On la supprime si les deux
conditions suivantes sont vraies :
- sa longueur est **≤ `LOLLIPOP_MAX_M` = 800 m** ;
- sa part en forêt, pondérée par la longueur (`forest_share` des arêtes), est **< 50 %**.

Après la coupe, on relance l'élimination des allers-retours stricts (même arête, sens opposé, devenues
voisines). Dans l'exemple, c'est elle qui retire la montée et la descente de S. Kricq une fois le
tour du parking supprimé. On recommence jusqu'à ce que rien ne change.

La coupe a lieu **avant** le calcul de longueur. `_fit_radius` compense donc la distance perdue de
lui-même.

Garde-fou : on ne coupe jamais si la boucle repasserait uniquement par le départ (le retour final
au départ n'est pas une raquette), ni si le chemin restant devient vide.

### B. Points de passage (`search.py`, `_nearest_node`, `graph.py`, `osm.py`)

`_nearest_node` ignore les arêtes de type `service=parking_aisle` ou `service=driveway`. Il prend
l'arête admissible la plus proche, toujours dans le rayon `SNAP_MAX_M`. Ces voies restent dans le
graphe et A\* peut toujours les emprunter. Pour cela, le graphe garde l'information sous la forme
d'un booléen sur `Edge` (par exemple `no_waypoint`), calculé depuis les étiquettes OSM au moment de
construire le graphe. Le cache disque contient l'OSM brut, donc aucune purge n'est nécessaire.

## Laissé au constructeur

- Le nom exact des constantes et du champ, ainsi que la reprise du champ dans les copies d'`Edge`
  (scission par `snap`, `graph.py`).
- Les tests : une raquette urbaine coupée (avec l'aller-retour d'accès retiré), une raquette en
  forêt conservée, une raquette de plus de 800 m conservée, et un point de passage qui ne tombe
  pas sur une allée de parking.
