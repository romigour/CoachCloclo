# Packs de cartes

Un pack couvre une ville et ses environs (carré d'au plus 2° de côté). Chaque pack est décrit
par un fichier `cartes/packs/<nom>.toml` ; les zips sont construits par la CI et publiés dans
la release `cartes` (pre-release).

## Format

```toml
nom = "nancy"
centre = [48.6921, 6.1844]   # [latitude, longitude]
rayon_km = 15                # demi-côté du carré couvert, de 0 (exclu) à 50
```

- `nom` : 2 à 40 caractères, minuscules sans accent, chiffres et tirets, et identique au nom
  du fichier (`nancy.toml`). L'app l'affiche avec une majuscule (« Nancy »).
- Aucune autre clé n'est acceptée.
- L'emprise ne doit pas chevaucher celle d'un autre pack du catalogue (modifier son propre
  pack est une mise à jour, pas un conflit).

## Ce que fait la CI

- Sur une pull request qui touche `cartes/packs/*.toml` : `coach parcours-pack-check <fichier>`
  valide le format, le nom et l'absence de chevauchement.
- Après la fusion : `coach parcours-pack --spec <fichier>` construit le zip et met à jour
  `catalogue.json`, puis les publie dans la release `cartes`. À chaque republication,
  l'ancien zip du même pack est retiré de la release.

## Proposer un pack sans l'app

1. Créer `cartes/packs/<nom>.toml` avec le format ci-dessus (centre de la ville, rayon en km).
2. Vérifier en local : `coach parcours-pack-check cartes/packs/<nom>.toml`.
3. Ouvrir une pull request ; la CI valide le fichier, et le pack est publié après la fusion.

Depuis l'app, le bouton de proposition génère ce même fichier et ouvre la pull request.
