# Générer un parcours depuis une séance — design court

## Intention

Depuis une séance de Ma Semaine, ouvrir la page Parcours avec la distance et le
dénivelé de la séance déjà réglés, pour trouver vite un tracé adapté à la séance.
Le choix du départ reste à l'utilisateur.

## Objectifs

- Un bouton « Générer un parcours » sur la carte de séance (`SessionCard.svelte`),
  placé avant les autres actions (« Envoyer sur la montre », « Changer de jour »…),
  quel que soit le statut de la séance.
- Au clic : ouverture de `#/parcours`, formulaire affiché avec :
  - type « Boucle » ;
  - distance estimée de la séance ;
  - dénivelé « Plat » si `d_plus_m` est vide ou nul, sinon « D+ cible » = `d_plus_m`.
- Le départ reste celui que la page mémorise déjà (`localStorage`) : inchangé.

## Non-objectifs

- Pas de bouton pour les séances vélo (`sport === "bike"`).
- Pas de bouton pour les séances pilotées à la FC (`target_kind === "hr"`).
- Pas de lien partageable ni de valeurs qui survivent à une actualisation.
- Pas de lancement automatique de la génération.

## Estimation de la distance

Pour chaque étape (répétitions comprises) :
- étape en distance : `distance_m` ;
- étape en durée : `duration_s` ÷ allure au milieu de sa zone
  (moyenne des deux bornes de `currentZones().pace[zone]`, en s/km).

Somme en km, arrondie au 0,5 km, puis bornée à la plage du générateur (3 à 60 km).

Bouton masqué quand l'estimation est impossible : zones d'allure inconnues, ou une
étape en durée sans zone (ou de zone absente des allures).

Fonction pure dans `web/src/lib/` (testable seule), qui renvoie la distance ou `null`.

## Approches

- **A — Bon de commande en `sessionStorage` (retenue).** La carte écrit
  `{ distance_km, d_plus_m }` sous une clé dédiée puis ouvre `#/parcours` ; la page
  le lit au montage, règle le formulaire et efface la clé. Même mécanisme que celui
  que la page utilise déjà pour la génération suivie ; routage inchangé.
- B — Paramètres dans l'adresse (`#/parcours?km=…`). Partageable, mais le routage
  de `App.svelte` compare l'adresse exactement : il faudrait le modifier pour un
  bénéfice faible.
- État partagé en mémoire : écarté, plus de code que A sans gain.

## Comportement de la page Parcours

- Arrivée avec un bon de commande : le formulaire s'affiche même si des propositions
  précédentes sont à l'écran (lien « Revenir aux propositions » existant).
  Si une génération est en cours, elle continue de s'afficher ; les valeurs sont
  appliquées au formulaire pour l'étape suivante. *(appel du constructeur)*
- Le réglage du dénivelé de `RouteForm.svelte` (aujourd'hui interne) devient
  pilotable depuis la page (`$bindable`), comme `kind` et `distance`.

## Laissé au constructeur

- Nom de la clé `sessionStorage` et forme exacte du helper d'écriture/lecture.
- Libellé et style du bouton (bouton secondaire, cohérent avec « Changer de jour »).
- Visibilité en lecture seule (PWA mobile) : la page Parcours y existe ; le bouton
  suit la même règle que les autres actions de la carte (masqué si `readonly`).
- Tests : estimation de la distance (unitaires), présence/absence du bouton
  (`SessionCard.test.ts`), pré-remplissage (`Parcours.test.ts`).
