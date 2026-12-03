# Envoyer un parcours généré sur la montre — design

## Intention

Sur l'écran Parcours, à côté de « Télécharger le GPX », un bouton envoie la proposition choisie
dans les Parcours (courses) de Garmin Connect. La montre le récupère à sa synchro, et l'athlète le suit
en navigation pendant la sortie. On évite ainsi le passage par un fichier et l'import manuel dans
Garmin Connect. Avant l'envoi, on propose un nom par défaut, modifiable.

## Objectifs / non-objectifs / anti-objectifs

- **Objectif** : un clic, un nom (pré-rempli et modifiable), et le parcours est dans Garmin Connect, prêt pour la montre.
- **Non-objectifs** : lien avec le plan ou une séance, date de planification, suivi « déjà envoyé »,
  mise à jour ou suppression d'un parcours envoyé, points d'intérêt (ravitos), version mobile.
- **Anti-objectif** : un parcours sur la montre qui diffère du GPX téléchargé (tracé, distance, D+).

## Contraintes

- La version mobile (lecture seule) n'a pas d'écran Parcours (`App.svelte`, `ROUTES` en `READONLY`).
  Le bouton n'y existe donc pas, sans rien ajouter.
- L'API « course » de Garmin n'est pas officielle. `garminconnect` 0.3.x fournit
  `create_course(course: dict)` (`POST /course-service/course`).
- Test du 2026-12-02 : Garmin a refusé (400) un parcours où manquaient type, visibilité, système de
  coordonnées, distance, cadre et départ. Il a accepté (courseId 533096206) un corps contenant les champs
  ci-dessous, et la montre l'a affiché et suivi en navigation.

## Approches considérées

- **A. Import GPX (`/course-service/course/import`) puis création** : l'import ne fait que découper le
  tracé et calculer les distances. Il perd l'altitude et laisse vides tous les autres champs. Il faut donc
  deux appels pour presque rien.
- **B. Création directe (retenue)** : on construit nous-mêmes le parcours complet à partir de la trace et
  on fait un seul appel. Le format est connu (test ci-dessus). Les chiffres sont ceux de l'écran.
- (Écartée : téléchargement du GPX puis import manuel : c'est la situation actuelle.)

## Design

**Source de la trace** : le texte GPX du job (`ParcoursRunner`, `job.gpx[proposal_id]`), c'est-à-dire
le fichier même du téléchargement, avec tous ses points et leur altitude. La `geometry` de la
proposition est simplifiée et sans altitude : elle n'est pas utilisée.

**Construction** (`coach/export/garmin_course.py`, fonction pure, GPX + nom → dict) :
- `geoPoints` : `{latitude, longitude, elevation, distance, timestamp: None}`, avec la distance cumulée
  calculée par `haversine_m` ;
- `courseName` : le nom choisi ; `activityTypePk` = 1 (course à pied) ; `rulePK` = 2 (privé) ;
  `sourceTypeId` = 3 ; `coordinateSystem`, `originalCoordinateSystem` et `targetCoordinateSystem` = `"WGS84"` ;
- `distanceMeter`, `elevationGainMeter`, `elevationLossMeter` calculés sur ces points ;
- `startPoint` = premier point, `boundingBox` (min/max lat/lon, drapeaux `…IsSet` à vrai) ;
- `courseLines` = une ligne `{sortOrder: 1, numberOfPoints, distanceInMeters, bearing: 0}` ;
- `coursePoints` vide, booléens (`favorite`, `hasPaceBand`…) à faux, le reste à `None`.

**Garmin** : `GarminPort.create_course(course: dict) -> int` (courseId). Le client réel passe par
`_call(self._api.create_course, …)` puis `_id(resp, "courseId")`. Le fake le garde en mémoire
(`courses`), avec `fail_on` comme les autres écritures.

**Service et API** : `POST /api/parcours/jobs/{job_id}/proposals/{proposal_id}/garmin`, corps `{name}`,
réponse `{course_id}`. 404 si le job ou la proposition n'existe plus. Nom vide après `strip` → 422.
Les erreurs Garmin passent par le mapping existant (401/429/502). Le service lit le GPX du runner,
construit le parcours et l'envoie.

**Écran** : bouton « Envoyer sur la montre » à côté de « Télécharger le GPX ». Au clic, un petit panneau
s'ouvre avec un champ « Nom du parcours », pré-rempli par `route_name` (« Boucle 12,3 km · D+ 240 m »),
et les boutons « Envoyer » et « Annuler ». Pendant l'envoi, le bouton est désactivé. En cas de succès,
on affiche « Parcours envoyé : synchronise ta montre pour le retrouver dans Navigation ». En cas
d'erreur, on affiche le message de l'API. Pour récupérer le nom par défaut, la proposition expose un
champ `name` (calculé par `route_name` au moment de la génération).

## Choix laissés au builder (signalés comme miens)

- Nom limité à 60 caractères (limite exacte de Garmin inconnue) : champ `maxlength` et validation côté API.
- Envoyer deux fois crée deux parcours : c'est accepté, sans dédoublonnage.
- Garder ou réduire le nombre de points : on garde tous les points du GPX. Le test en a accepté 2 716.
- Forme exacte du panneau (popover sous le bouton ou petite boîte de dialogue) : suivre les composants
  existants de l'écran.
- Premier envoi réel pendant l'implémentation : avec l'accord de l'athlète, puis suppression du parcours de test.
