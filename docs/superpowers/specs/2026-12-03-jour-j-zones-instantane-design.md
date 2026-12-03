# Jour J : zones FC du dernier instantané

## Pourquoi

Sur un objectif dont la stratégie Jour J n'existe pas encore, comme le Trail de 57 km, l'ouverture de la page
échoue (422), tout comme « Demander les conseils du coach » : « FC repos inconnue : synchronise ta montre
avec Garmin Connect ». Pourtant, l'appli connaît la FC repos, saisie à la main (50).

Cause : `_capture_basis` (`coach/services/race_strategy.py`) calcule les zones FC avec
`garmin.metrics().hr_rest`, la valeur brute de Garmin, vide en ce moment. Il ignore l'ordre suivi partout
ailleurs (saisie, puis moyenne des nuits, puis dernière moyenne, puis Garmin) et dont le résultat est
enregistré dans l'instantané athlète. Le bouton « Actualiser » (`refresh_basis`) a le même défaut.

Effet secondaire côté page : quand le chargement d'un objectif échoue, `Race.svelte` garde la vue de
l'objectif précédent. Le guide affiché n'est donc pas le bon, et le bouton des conseils envoie la demande
pour l'objectif sélectionné.

## Objectifs

- Les zones FC de la base Jour J sont celles du dernier instantané enregistré, c'est-à-dire celles des
  séances, avec la FC repos retenue.
- On peut ouvrir un objectif, l'actualiser et demander les conseils même quand Garmin ne fournit pas de
  FC repos ce jour-là.
- Quand le chargement d'un objectif échoue, la page n'affiche plus la vue d'un autre objectif.

## Non-objectifs

- Ne pas toucher à la façon dont la FC repos est choisie, ni aux instantanés.
- Ne pas changer les prédictions de temps et l'allure seuil de la base : elles restent lues sur Garmin.
- Ne pas recalculer les bases Jour J déjà enregistrées.

## Approches

- **Zones du dernier instantané** (retenue) : `_capture_basis` prend `hr` dans le `zones_json` de
  `repo.latest_snapshot()`. Elles sont cohérentes avec les séances et la FC repos y est déjà résolue,
  pour très peu de code.
- Recalcul complet : `_capture_basis` appelle `resolve_rest_hr`. Le résultat est le même, mais la logique
  est en double et les nuits sont relues sur Garmin à chaque capture. Écartée.

## Conception

- `_capture_basis(repo, garmin)` : les prédictions et l'allure seuil viennent toujours de
  `garmin.metrics()`. Pour `hr`, on prend `Zones.model_validate_json(last.zones_json).hr` du dernier
  instantané s'il existe. Sinon, on garde le comportement actuel : `zones_from_metrics(m).hr`, qui donne
  la même erreur quand Garmin n'a rien. Les deux appelants (`_get_or_create`, `refresh_basis`) passent
  `repo`.
- `Race.svelte` : si `load` échoue alors que la vue affichée appartient à un autre objectif
  (`view.goal_id !== goal.id`), la vue et le brouillon sont vidés. Une erreur sur le même objectif, par
  exemple « Actualiser » ou « Enregistrer », laisse la vue en place, comme aujourd'hui. Le mode lecture
  seule (`missing`) n'est pas modifié.
- Tests :
  - service : FC repos Garmin vide et instantané présent, la stratégie est créée avec les zones de
    l'instantané ;
  - service : sans instantané, l'erreur actuelle est conservée ;
  - page : un changement d'objectif dont le chargement échoue ne montre plus l'ancienne vue.

## Laissé au développeur

- Nommage, et éventuelle factorisation de la lecture des zones de l'instantané (`/api/zones` fait déjà
  la même chose).
