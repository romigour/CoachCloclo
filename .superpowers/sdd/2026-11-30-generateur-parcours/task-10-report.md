# Task 10 report (transcribed by controller from implementer's reply; implementer did not write the file)

Status: DONE_WITH_CONCERNS. Commit a5c0fb4 feat(parcours): commande de calage du D+.
Tests: tests/parcours + tests/test_cli.py + tests/services/test_parcours.py = 220 passed. RED: ModuleNotFoundError coach.parcours.calibration. Full suite: 1834 passed, 1 failed (test_httpx_not_loaded_at_startup — pre-existing from Task 9, fails identically at HEAD~1).
Changes: zone.py new public ZoneStore.elevation_tiles(bbox, progress, cancelled), load() reuses it; coach/parcours/calibration.py (SIGMAS, CalibrationRow, _score, calibrate); coach/cli.py `parcours-calage`; tests/parcours/test_calibration.py (zigzag GPX generated in test with σ=3 grid elevations).
Beyond brief: optional `warn` callback (CLI prints "Attention : ..."); unreadable / no-elevation / uncovered files skipped; σ with no usable pair scores NaN; CLI exits 1 with "Aucun fichier exploitable." if none usable; prints "σ conseillé : 3.0" and "Objectif : écart moyen ≤ 10 %".
Concern: calibration.py imports private helpers _dlat/_dlon from zone.py.
# Task 10 - rapport (calage du D+)

Implémenté : ZoneStore.elevation_tiles, coach/parcours/calibration.py, commande `parcours-calage`, tests/parcours/test_calibration.py (commit a5c0fb4).

## Correctifs de revue
- cli.py : imports de calibration/zone déplacés dans `parcours_calage` (démarrage sans numpy/PIL/httpx). gpxpy reste chargé : il l'est déjà par coach.api.app, hors périmètre.
- Tous les scores NaN : message « Aucun σ comparable : D+ nul sur tous les fichiers. », exit 1 ; « n/a » au lieu de « nan % ».
- ZoneUnavailable sur un fichier : avertissement, fichier suivant.
- `_dlat/_dlon` renommés publics `dlat_km/dlon_km` dans zone.py.
- Tests : test_cli_import_is_light, test_cli_flat_tracks_give_clear_message, test_unavailable_zone_skips_file ; test CLI patche `coach.parcours.zone.default_store`.
- Commande : `uv run pytest tests/parcours tests/test_cli.py tests/storage/test_libsql_dialect.py -q` -> tous verts.
