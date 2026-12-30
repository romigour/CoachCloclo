import json
from datetime import date

from coach.garmin.port import ActivitySummary, LapSummary
from coach.plan.repo import Repo
from coach.services.activities import store_summaries


def _summaries():
    return [
        ActivitySummary(
            garmin_id=i,
            date=date(2026, 1, i),
            type_key="running",
            duration_s=3000,
            distance_m=10000,
            raw={"id": i},
        )
        for i in (1, 2)
    ]


def test_store_summaries_skips_existing(repo):
    assert store_summaries(repo, _summaries()) == (2, 0)
    assert store_summaries(repo, _summaries()) == (0, 0)
    assert len(repo.all_activities()) == 2
    assert repo.all_activities()[0].avg_pace_s_km == 300


def test_store_summaries_survives_concurrent_insert(repo, monkeypatch):
    store_summaries(repo, _summaries()[:1])
    monkeypatch.setattr(Repo, "activity_by_garmin_id", lambda self, gid: None)
    assert store_summaries(repo, _summaries()[:1]) == (0, 0)
    assert len(repo.all_activities()) == 1


def test_store_summaries_updates_corrected_activity(repo):
    """Activité corrigée dans Garmin (type, distance, nom) : la base suit, le rattachement reste."""
    store_summaries(repo, _summaries())
    first = repo.activity_by_garmin_id(1)
    first.session_id, first.match_source = 12, "manual"
    repo.update(first)
    repo.save_laps(first.id, [LapSummary(index=0, duration_s=600, distance_m=2000)])

    fixed, other = _summaries()
    fixed = fixed.model_copy(update={"type_key": "trail_running", "distance_m": 12000, "raw": {"id": 1, "activityName": "Côtes"}})
    assert store_summaries(repo, [fixed, other]) == (0, 1)

    row = repo.activity_by_garmin_id(1)
    assert (row.id, row.type_key, row.distance_m, row.avg_pace_s_km) == (first.id, "trail_running", 12000, 250)
    assert "Côtes" in json.loads(row.raw_json)["activityName"]
    assert (row.session_id, row.match_source) == (12, "manual")
    assert repo.laps(first.id) is None  # distance changée : tours à relire
    assert store_summaries(repo, [fixed, other]) == (0, 0)


def test_store_summaries_keeps_laps_when_only_the_name_changes(repo):
    store_summaries(repo, _summaries())
    act = repo.activity_by_garmin_id(1)
    repo.save_laps(act.id, [LapSummary(index=0, duration_s=600, distance_m=2000)])
    renamed = _summaries()[0].model_copy(update={"raw": {"id": 1, "activityName": "Côtes"}})
    assert store_summaries(repo, [renamed]) == (0, 1)
    assert len(repo.laps(act.id)) == 1
