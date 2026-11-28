# Prédicteur de temps : partir de la forme du moment

## Pourquoi

Dans Stats > Progression, le « Prédicteur de temps » recopie les records. Pour chaque
distance, il part de la référence la plus proche en distance : avec un record sur 10 km,
la référence la plus proche du 10 km est ce record lui-même, et la « prédiction » est
le record. Comme Garmin fournit des records sur 5 km, 10 km, semi et marathon, chaque
ligne affiche un record au lieu d'une prédiction.

Le but est de savoir ce que je vaux aujourd'hui sur chaque distance.

## Approches

- **A. Partir des autres distances** : chaque distance calculée depuis la plus proche
  des autres distances, avec le record affiché à côté. Ça montre le potentiel sur chaque
  distance, mais pas la forme du moment. Écartée.
- **B. Partir de la forme du moment** (choisie) : une seule référence, la course ou le
  record le plus récent, et toutes les distances en sont déduites par Riegel.

## Ce qui change

- `predictions(refs)` choisit **une référence** : la plus récente (date la plus
  récente ; à date égale, une compétition passe avant un record Garmin, car son temps est
  officiel).
- Toutes les distances sont calculées depuis cette référence (Riegel, exposant 1,06).
  Sur sa propre distance, la ligne affiche son temps réel, marquée comme la référence.
- Les références restent celles d'aujourd'hui : compétitions sur route et records
  Garmin de moins d'un an, sur 5 km, 10 km, semi ou marathon.
- Le sous-titre de la carte dit qu'on part du résultat le plus récent.
- Le texte d'analyse (« Marathon : environ … aujourd'hui ») ne change pas.

## Mes choix (à corriger si besoin)

- **Limite de distance relevée de 4 à 4,5** : avec 4, un 10 km récent ne donnerait
  aucun marathon (rapport 4,2), et le choix B porte tout sur une seule référence.
  Avec 4,5, 10 km ↔ marathon passe ; 5 km ↔ marathon (rapport 8,4) reste exclu.
- **Pas de repli** sur une référence plus ancienne pour les distances exclues : la
  ligne disparaît, comme aujourd'hui.
- La ligne de la référence affiche « ta référence, le 12 oct. » au lieu de
  « d'après … ».

## Hors champ

- Pas de nouvelle formule (VDOT, etc.), pas de mélange de plusieurs références.
- Pas de changement côté serveur (`coach/`).

## Tests

- `predict.test.ts` : la référence est la plus récente, même si une autre est plus
  proche en distance ; à date égale, la compétition l'emporte ; 10 km → marathon prédit ;
  5 km → marathon exclu ; sur sa distance, la référence garde son temps.
- `Stats.test.ts` : adapter si l'affichage de la carte est vérifié.
