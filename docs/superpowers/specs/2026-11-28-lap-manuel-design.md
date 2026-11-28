# Lap manuel pour les séances fractionnées — design

## Intention

Sur une séance fractionnée (côtes, seuil, VMA…), le chrono de l'échauffement ou de la récup se termine
souvent avant que l'athlète soit revenu au pied de la côte (ou au point de départ de la série). L'option
« Lap manuel » lui permet de lancer lui-même chaque série avec le bouton Lap de la montre.

## Objectifs

- Une case à cocher dans la fenêtre « Envoyer sur la montre » : « Lap manuel : échauffement et récups se
  terminent au bouton Lap ».
- La case est proposée seulement pour les séances qui contiennent au moins un bloc de répétition.
- Une fois cochée, l'**échauffement** et les **récups** se terminent au bouton Lap
  (condition de fin Garmin `lap.button`) au lieu du chrono ou de la distance. Les étapes d'effort et le
  retour au calme ne changent pas.
- Sur ces étapes, la zone cible est conservée. La durée ou la distance prévue est ajoutée en note
  (`description`, ex. « ≈ 1 min 15 en Z1 ») pour servir de repère sur la montre.
- Le choix est enregistré sur la séance. Tous les renvois automatiques à la montre le conservent :
  changement de jour, nouvelle FC repos, proposition du coach appliquée, nouvelle tentative après une
  erreur de synchro.

## Hors périmètre

- Les réglages par défaut selon le type de séance (approche B), à ajouter éventuellement plus tard comme
  valeur initiale de la case.
- Modifier l'option sur une séance déjà envoyée. L'envoi n'accepte que les séances « à envoyer » : pour
  changer d'avis, il faut retirer la séance de la montre puis la renvoyer.
- Le workout du Jour J (plans de course), qui reste inchangé.

## Anti-objectifs

- Un renvoi automatique qui remettrait la séance au chrono sans prévenir.
- Un rapprochement tours ↔ étapes qui ne marcherait plus. Le découpage en étapes (et donc le
  `step_order` FIT) doit rester identique : seule la condition de fin change.

## Approches envisagées

- **A. Case dans la fenêtre d'envoi, enregistrée par séance (retenue).** C'est la plus directe, et
  l'athlète décide séance par séance (Lap pour des côtes, chrono pour un seuil sur piste).
- **B. Réglage général par type de séance.** Rien à cocher à chaque envoi, mais moins souple et un écran
  de réglages en plus. Écartée pour l'instant.
- **Option appliquée à l'envoi sans être enregistrée.** Rejetée : le premier renvoi automatique
  l'aurait perdue.

## Ce qui est décidé

- Nouvelle colonne `Session.lap_manual: bool = False`, ajoutée par `_migrate`
  (`BOOLEAN NOT NULL DEFAULT 0`).
- `POST /sessions/{id}/export` accepte `lap_manual` (facultatif, `false` par défaut). Le service
  `export_session` l'enregistre sur la séance avant l'upload.
- `session_to_workout_json(..., lap_manual=...)` : quand le paramètre est vrai, les étapes `warmup` et
  `recovery` reçoivent `endCondition = {conditionTypeId: 1, conditionTypeKey: "lap.button"}`, sans
  `endConditionValue`, avec la note de durée ou de distance. `_upload_and_schedule` passe
  `session.lap_manual`, ce qui couvre automatiquement tous les renvois.
- Le front reçoit `lap_manual` dans le type `Session`. `ExportDialog`, en mode « export », affiche la case
  si la séance contient un bloc de répétition, puis la transmet à `api.exportSession`.

## Laissé au constructeur

- La formulation exacte de la note de durée (réutiliser le format des libellés d'étapes existants si
  possible).
- La propagation éventuelle de la colonne vers le schéma Turso / PWA en lecture seule, si ce schéma
  reprend les colonnes de `session`.
- Les tests : export JSON (étapes concernées et non concernées), persistance et renvoi, affichage
  conditionnel de la case.
