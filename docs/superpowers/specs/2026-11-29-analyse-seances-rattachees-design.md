# Bouton d'analyse des séances rattachées

## Intention

Quand on rattache une activité à une séance, l'analyse par Claude n'a lieu qu'à la synchro suivante, en pratique au
redémarrage de l'application. L'utilisateur ne sait pas qu'une analyse attend et doit relancer l'appli pour l'obtenir.
On veut le prévenir qu'une analyse est en attente et lui laisser la lancer quand il le souhaite, en un clic.

## Objectifs / non-objectifs

- Objectif : afficher un bandeau avec un bouton dès qu'au moins une séance rattachée attend son analyse.
- Non-objectif : lancer l'analyse automatiquement après le rattachement. Rattacher plusieurs activités d'affilée
  déclencherait alors plusieurs appels à Claude, chacun avec une vue partielle.
- Anti-objectif : deux boutons qui lancent le même appel à Claude (un pour les objectifs, un pour les séances).

## Approches

1. **Étendre le bandeau « Mettre à jour l'entraînement » existant** (`AdjustBanner`). **Retenue.** Le bouton appelle
   déjà `POST /cycle/adjust`, et `request_adjustment` transmet déjà les séances de `pending_done` puis les retire de
   l'attente. Un seul appel couvre les objectifs changés et les séances à analyser.
2. Un indicateur dans la barre latérale, à côté de Synchroniser. Il serait visible partout, mais ferait doublon avec le
   bandeau quand les objectifs ont aussi changé.
3. Un bouton qui relance toute la synchro. Il ferait double emploi avec Synchroniser et passerait inutilement par Garmin.

## Conception

- **Serveur** : `_cycle_dict` expose `pending_done`, le nombre de séances de la file `pending_done` encore réalisées
  et rattachées dans ce cycle (même filtre que `done_pairs`). On compte uniquement celles-là pour que le bandeau
  n'annonce pas une séance que Claude ne recevrait pas.
- **Type** `Cycle` (web/src/lib/api.ts) : `pending_done: number`. Pour la lecture Turso (PWA en lecture seule), la
  valeur vaut 0 : le bandeau n'y propose de toute façon pas d'action.
- **Bandeau** `AdjustBanner` : il s'affiche si `adjust_due || pending_done > 0` (plan validé, pas à régénérer, comme
  aujourd'hui). Le titre dépend du cas :
  - séances seules : « N séance(s) réalisée(s) à analyser » / « Lance l'analyse quand tu as fini tes rattachements. »,
    bouton « Analyser avec Claude » ;
  - objectifs seuls : texte et bouton actuels ;
  - les deux : « Tes objectifs ont changé et N séance(s) sont à analyser », bouton « Mettre à jour l'entraînement ».
- **Rafraîchissement** : après un rattachement ou un détachement, la page Semaine recharge déjà le plan
  (`onchanged={reload}`). Le bandeau apparaît ou disparaît sans action de l'utilisateur.
- La synchro au démarrage et le bouton Synchroniser continuent d'analyser la file comme aujourd'hui.

## Laissé au constructeur

- L'endroit exact du comptage (fonction utilitaire dans `coach/services/sync.py`, réutilisant `done_pairs`).
- Les tests : comptage côté API (rattachée, détachée, séance d'un autre cycle) et les trois libellés du bandeau.
