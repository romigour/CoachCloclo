# CoachCloclo

## Fin de développement : push sur master et release

Sauf consigne contraire dans le prompt de départ (« ne pousse pas », « fais une PR », « pas de release »…), un développement se termine sans demander confirmation par :

1. **Tests verts** si du code a changé : `uv run pytest`, et `npm test` dans `web/` si le front a changé. Si un test échoue, ne rien pousser : s'arrêter et le signaler.
2. **Commit** du travail, avec les messages habituels (`feat(scope): …`, `fix(scope): …`).
3. **Mise à jour sur master** : `git fetch origin` puis `git rebase origin/master`. Relancer les tests si master a bougé. En cas de conflit non trivial, s'arrêter et demander.
4. **Release**, sauf si le changement ne touche que la doc, `CLAUDE.md` ou la CI :
   - version suivante dans `pyproject.toml` : mineure (`1.8.0` → `1.9.0`) si le développement ajoute une fonctionnalité, corrective (`1.8.0` → `1.8.1`) sinon ;
   - `uv lock` pour reporter la version dans `uv.lock` ;
   - commit `chore: version X.Y.Z` avec ces deux fichiers seulement, puis `git tag vX.Y.Z`.
5. **Push** en une fois : `git push --atomic origin HEAD:master vX.Y.Z` (sans le tag s'il n'y a pas de release). Jamais de force push. Si le push est refusé parce que master a bougé, supprimer le tag local et reprendre à l'étape 3 (version à recalculer si une autre release est passée entre-temps).
6. **Ne pas suivre la release** : le tag déclenche `release.yml`, et c'est tout. Pas de `gh run watch` ni d'attente : donner la version poussée et le lien <https://github.com/romigour/CoachCloclo/actions>, puis s'arrêter.

Le travail se fait dans un worktree : `master` est déjà extraite dans le dépôt principal, donc on pousse `HEAD:master` depuis la branche du worktree, sans `git checkout master`.
