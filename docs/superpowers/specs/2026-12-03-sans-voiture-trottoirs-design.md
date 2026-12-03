# « Sans voiture » : les trottoirs ne comptent plus — design

Date : 2026-12-03 · Taille : petite modification

## Intention

« Sans voiture » veut dire **loin de la circulation**, pas « hors de la chaussée ».
Aujourd'hui, un trottoir cartographié à part (`highway=footway` + `footway=sidewalk`) ou une
piste cyclable le long d'un boulevard est classé `car_free` : il compte dans la part Sans
voiture (100 % sur un tracé urbain qui suit les rues) et, pire, le profil « Sans voiture »
le préfère à la rue (coût 1,0 contre 2,5 à 12). Le générateur choisit donc activement les
trottoirs.

## Objectifs

- Un tronçon piéton ou cyclable qui longe une route ouverte aux voitures ne compte plus
  comme sans voiture, ni dans la part affichée, ni dans le coût de recherche.
- Il prend le coût de la route qu'il longe : un trottoir de boulevard coûte comme le
  boulevard, celui d'une rue résidentielle comme une petite route.

## Non-objectifs

- Pas de changement d'interface : le libellé et la colonne « Sans voiture » restent.
- Pas de nouvelle préférence ou case à cocher.
- Le « quasi sans voiture » (`living_street`, `service`, `track` revêtue) n'est pas touché.

## Anti-objectifs

- Déclasser un vrai chemin qui passe simplement près d'une route sur quelques mètres
  (traversée, point de contact).
- Rendre la construction du graphe nettement plus lente en ville.

## Approches considérées

- **A. Tags OSM seuls** — `footway=sidewalk|crossing`, etc. Simple, sans faux positif, mais
  rate les trottoirs et pistes cyclables non taggés.
- **B. Géométrie seule** — un chemin qui longe une route prend sa classe. Couvre les cas
  non taggés, mais rate un trottoir taggé dont la route sort de la zone chargée.
- **C. Les deux (choisie)** — tags d'abord (fiables, gratuits), géométrie ensuite pour le
  reste. Choisie parce que A seul laisse passer une partie des cas urbains et que B seul
  ignore une information explicite.

## Design

1. **Par les tags** (`osm.classify`) : sont « bord de route » les voies
   `footway=sidewalk|crossing`, `path` avec `footway=sidewalk`, `cycleway=crossing`, et les
   `cycleway` / `footway` marqués `cycleway=sidewalk` ou équivalent. Cette règle passe
   **avant** la règle « accès motorisé interdit » : un trottoir est souvent
   `motor_vehicle=no` et ne doit pas redevenir `car_free` pour autant.
2. **Par la géométrie** (`graph.build_graph`, au même endroit que la part en forêt, sur
   les points rééchantillonnés tous les 20 m) : pour chaque arête `car_free` de type
   `footway`, `path` ou `cycleway`, on mesure la part de ses points situés à moins de
   **15 m** d'une voie `small_road`, `road` ou `major_road`. Au-delà de **60 %**, l'arête est
   reclassée. L'index spatial des segments de routes est une grille, comme `ForestIndex`.
3. **Classe retenue** : la classe routière majoritaire parmi les points proches d'une
   route, à égalité la plus haute (`major_road` > `road` > `small_road`). Majoritaire plutôt
   que maximale : le trottoir d'une rue résidentielle qui débouche sur un boulevard reste
   une petite route. Un tronçon taggé trottoir sans route trouvée à
   proximité devient `small_road`.
4. **Part Sans voiture** (`trace.py`) : inchangée dans sa formule (`car_free` + `steps`) ;
   elle baisse d'elle-même puisque les trottoirs ne sont plus `car_free`.

Le cache disque garde les réponses Overpass brutes, tags compris : le reclassement
s'applique dès la prochaine génération, sans migration ni re-téléchargement.

## Laissé au constructeur (mes choix, ajustables)

- Seuils 15 m et 60 % : constantes nommées en tête de module, à ajuster après essai sur une
  zone urbaine réelle (Nancy, le cas du guide).
- Liste exacte des tags « bord de route » : partir de la liste ci-dessus, compléter si des
  tests sur des données réelles en montrent d'autres.
- Granularité : l'arête (way coupé aux intersections), pas le way entier, pour qu'un chemin
  qui longe une route puis entre dans un parc ne soit déclassé que sur la partie longeante.
- Tests : `classify` sur les nouveaux tags ; `build_graph` avec un footway parallèle à une
  route à 8 m (reclassé) et un autre à 40 m (inchangé) ; un chemin qui ne touche la route
  qu'à une extrémité reste `car_free`.
- Budget de performance : la construction d'une zone urbaine ne doit pas ralentir de plus
  de ~15 %.
