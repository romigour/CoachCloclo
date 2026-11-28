# Retouches visuelles : calendrier de régularité et tuile Garmin

## Intention

Deux détails visuels à corriger :

1. Dans le calendrier de régularité (Statistiques), en **mode sombre seulement**, les couleurs « 30 à 59 min » (brun) et « ≥ 1 h 30 » (pêche) sont dans le mauvais ordre. Le mode clair est déjà correct (pêche → orange → brun).
2. La tuile Garmin de la barre latérale prend trop de place.

## Objectifs

- Calendrier, mode sombre : « 30 à 59 min » prend la couleur pêche (`--z5`), « ≥ 1 h 30 » prend le brun (`--z3`). La légende suit, puisqu'elle est construite à partir des mêmes tranches.
- Tuile Garmin, état « connecté » : le bouton de synchronisation passe sur la ligne « Garmin connecté », calé à droite, et n'affiche plus que l'icône. Le texte « Dernière synchro à HH:MM » passe en 12 px.

## Hors périmètre

- La rampe `--z1` … `--z5` du thème sombre reste telle quelle. Les profils de séance, le graphique Intensité, le profil de dénivelé et la courbe de fatigue ne changent pas.
- Mode clair du calendrier : inchangé.
- Tuile Garmin, états « Connexion requise » et « Indisponible » (lien « Se connecter ») : inchangés.

## Approches envisagées

- **Calendrier seulement (retenue)** : dans `ConsistencyCalendar.svelte`, on échange les couleurs des tranches 30 à 59 min et ≥ 1 h 30 quand le thème effectif est sombre (`effectiveScheme()`). Le changement reste local aux stats, ce que tu as demandé.
- Échanger `--z3` et `--z5` dans le thème sombre : écartée, car elle changerait tous les graphiques d'intensité de l'app.

## Conception

**Calendrier** (`web/src/components/stats/ConsistencyCalendar.svelte`)
- `pieces` lit le thème effectif. En sombre, les couleurs deviennent `z[1]`, `z[4]`, `z[3]`, `z[2]` ; en clair, elles restent `z[1]`, `z[2]`, `z[3]`, `z[4]`. On met à jour le commentaire.

**Tuile Garmin** (`web/src/components/Sidebar.svelte`, `web/src/app.css`)
- Une ligne d'en-tête : point + libellé à gauche, bouton icône à droite (`justify-content: space-between`).
- Le bouton est carré, environ 28 px, et ne contient que l'icône `sync`. Son `aria-label` et son `title` valent « Synchroniser », ou « Synchronisation… » pendant la synchro. Les tests qui le cherchent par son nom passent donc toujours.
- Pendant la synchro, l'icône tourne (animation `spin` existante) et le bouton reste désactivé, avec `aria-busy`.
- « Dernière synchro à HH:MM » est affiché sous l'en-tête en 12 px.

## Laissé au builder

- Le style exact du bouton icône (bordure, fond au survol), à aligner sur les boutons de l'app.
- Les tests : ajouter l'inversion des couleurs du calendrier en sombre (clair inchangé) et le nom accessible du bouton icône.
