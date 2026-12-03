# Curseur partagé carte ↔ profil d'altitude (page Parcours)

## Intention

Sur la page Parcours, situer facilement un point du parcours choisi dans les deux sens.
- Du profil vers la carte : on voit une montée sur le profil et on veut savoir où elle est sur la carte.
- De la carte vers le profil : on veut connaître le relief (km, altitude) à un endroit du tracé.

## Objectifs

- Survoler le profil d'altitude affiche un point sur la carte, à la même distance sur le tracé choisi.
- Survoler le tracé choisi sur la carte (à moins d'environ 15 px) place le curseur du profil et affiche son infobulle (km, altitude).
- Quand la souris quitte le profil ou s'éloigne du tracé, l'indicateur disparaît.

## Hors champ

- Le tactile : le survol n'existe pas au doigt, on n'ajoute pas d'interaction de remplacement.
- La page Course, qui n'a pas de carte. Son profil d'altitude doit rester inchangé.
- Les propositions qui ne sont pas choisies (les tracés gris).

## À ne pas casser

- Un clic sur la carte place toujours le départ ou l'arrivée, comme aujourd'hui.
- La carte ne doit pas recentrer ni rezoomer pendant le survol.

## Approches envisagées

- **A. Un « km survolé » partagé par la page (retenue).** `Parcours.svelte` porte une seule valeur, `hoverKm: number | null`.
  - Le profil l'émet et l'affiche.
  - La carte l'émet en écoutant `mousemove` (point du tracé le plus proche) et l'affiche avec un marqueur.
  - Le tracé n'est pas rendu interactif, donc les clics ne changent pas.
- **B. Comme A, mais avec une polyline invisible élargie et survolable.** Écartée : cette polyline intercepterait les clics, qu'il faudrait renvoyer vers la carte. C'est plus fragile, sans rien apporter de plus.
- **C. Un plugin Leaflet d'élévation.** Écarté : il remplacerait le profil ECharts, ferait perdre le style de l'app et les segments colorés, et ajouterait une dépendance.

Choix retenu : A, déclenché au survol du tracé.

## Conception

- **`EChart.svelte`** : deux props facultatives.
  - Un rappel pour le mouvement de l'axe (événement `updateAxisPointer`, ou équivalent) et la sortie du graphique (`globalout`).
  - Un moyen de piloter le curseur depuis l'extérieur (`dispatchAction` `showTip` / `hideTip`, ou `updateAxisPointer`).
  - Les usages existants restent inchangés.
- **`ElevationProfile.svelte`** : deux props facultatives.
  - `cursorKm?: number | null` (entrée) affiche le curseur et l'infobulle à ce km.
  - `onhover?: (km: number | null) => void` (sortie).
  - Sans ces props, le comportement actuel ne change pas, ce qui couvre la page Course.
- **`RouteMap.svelte`** : deux props facultatives.
  - `cursorKm` dessine un marqueur rond, de la couleur du tracé avec un liseré blanc, sur le tracé choisi. Il est placé avec `pointAt`, non interactif, dans sa propre couche, pour ne pas redessiner tout le reste à chaque mouvement.
  - `onhover` : sur `mousemove`, on cherche le point du tracé choisi le plus proche en pixels écran. On émet son km s'il est à 15 px ou moins, sinon `null`. On émet aussi `null` sur `mouseout`.
- **`lib/parcours.ts`** : une fonction pure qui projette un point sur la polyline et renvoie la distance cumulée en mètres. Elle travaille en coordonnées projetées, avec le segment le plus proche et une interpolation. Elle est testée unitairement.
- **Correspondance des distances** : le km du profil (trace lissée côté serveur) peut différer légèrement de la longueur de `geometry`. On convertit en proportion : `m_geometry = km_profil / km_profil_total × longueur_geometry`, et l'inverse.
- **Changement de proposition choisie** : `hoverKm` repasse à `null`.

## Laissé au constructeur

- L'événement ECharts exact à utiliser pour lire la position du curseur, et comment le piloter.
- Le style fin du marqueur. Le test de proximité s'appuie sur les mêmes conversions écran que Leaflet.
