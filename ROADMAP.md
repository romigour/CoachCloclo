# Roadmap CoachCloclo

Idées d'amélioration, dans l'ordre où elles ont été notées.

## Fait

- [x] Renommer l'application en CoachCloclo
- [x] Mettre le projet sur GitHub ([romigour/CoachCloclo](https://github.com/romigour/CoachCloclo))
- [x] Installation facile sans cloner le projet : les scripts d'installation récupèrent la wheel de la dernière release GitHub (il reste à publier la première release, voir « Publier une version » dans le README)
- [x] Page de statistiques globales sur l'ensemble de mes données, avec filtres. Elle doit être belle mais surtout utile. Ajouter mes records sur les distances, les temps de course officiels et les classements si possible
- [x] Installateur Windows avec mise à jour intégrée (lancement sans terminal, écran d'accueil, mode LAN dans les Réglages)
- [x] Plusieurs objectifs avec priorité (Principal, Secondaire, Plaisir) et plan par cycles
- [x] Temps visé de l'objectif (fixé ou estimé par Claude) et modification de la date et du temps d'un objectif en cours
- [x] Demander des idées de fonctionnalités pour la suite de l'application (ajoutées ci-dessous)
- [x] Stratégie du jour J : allure ou temps par segment à partir du GPX (montées, descentes), calculés sur le temps visé (repli sur les données Garmin sans temps visé), plan de ravitaillement et barrières horaires en trail, export sur la montre
- [x] Icône des Réglages en engrenage
- [x] Choix du thème Auto / Clair / Sombre dans les Réglages
- [x] Disponibilités (jours possibles, sortie longue), imprévus (indisponibilité, blessure ou maladie, semaine allégée, fatigue) avec proposition d'ajustement, et séances vélo d'endurance douce
- [x] Nouveau logo (« C » en virage de piste) décliné en favicon, PWA et icône Windows
- [x] Allure min/km (ou plage de FC en bpm) à côté des zones dans le détail des séances
- [x] Statistiques en sous-pages (Aperçu, Progression, Charge, Intensité, Records & courses), avec charge d'entraînement, prédicteur de temps et phrases d'interprétation
- [x] Générateur de parcours autonome (boucles et A→B, contrôle de fiabilité, export GPX)
- [x] Générer un parcours depuis une séance du plan (sortie longue, côtes, seuil)
- [x] Génération des boucles par le relief : le D+ demandé est atteint quand le terrain le permet, sinon le meilleur D+ trouvé est annoncé
- [x] Points de passage et direction : parcours par des endroits posés sur la carte, ou vers un côté
- [x] Découvrir les côtes : relevé des montées autour d'un endroit, filtres, profil, et boucle qui passe par la côte choisie
- [x] Usure des chaussures : onglet Chaussures (km, seuil, date estimée de changement) et alerte masquable quand une paire approche de son seuil

## À faire

- [ ] Boucle par une côte éloignée en dénivelé « max » : quand le plus court tour par la côte prend déjà les trois quarts de la distance, la recherche ne trouve qu'une ou deux boucles au lieu de trois (Rue du Ruisseau depuis Maxéville, 20 km) ; borner la longueur des suites tant que la côte n'est pas montée
