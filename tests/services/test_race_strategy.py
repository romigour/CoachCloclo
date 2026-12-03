import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from coach.analysis.race_plan import AidStation, RaceBasis, RaceSettings
from coach.analysis.zones import Zones, hr_zones
from coach.garmin.port import FakeGarminClient, GarminUnavailable, Metrics
from coach.plan.models import AthleteSnapshot, GpxFile
from coach.services import CoachError
from coach.llm.provider import FakeLLMProvider
from coach.services.goals import GoalError, GoalInput, add_goal, remove_goal
from coach.services.race_strategy import (
    export_race,
    withdraw_race,
    get_race_view,
    race_line_for_prompt,
    race_plan_for,
    refresh_snapshot,
    refresh_basis,
    reimport_stations,
    save_settings,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "gpx"
METRICS = Metrics(hr_max=190, hr_rest=50, pred_10k_s=2880)


class CountingGarmin(FakeGarminClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metrics_reads = 0

    def metrics(self):
        self.metrics_reads += 1
        return super().metrics()


@pytest.fixture
def garmin():
    return CountingGarmin(metrics=METRICS)


def make_goal(repo, garmin, *, kind="trail", distance_km=10, gpx="trail_wpt.gpx"):
    data = GoalInput(
        type=kind,
        distance_km=distance_km,
        d_plus_m=300,
        race_date=date(2027, 2, 7),
        sessions_per_week=3,
        gpx=(FIXTURES / gpx).read_bytes() if gpx else None,
    )
    return add_goal(repo, garmin, data)[0]


def _drop_gpx(repo, goal):
    with repo.transaction() as db:
        row = db.get(GpxFile, goal.id)
        db.delete(row)


def set_target(repo, goal, seconds, source="user"):
    goal.target_time_s, goal.target_source = seconds, source
    return repo.update(goal)


def test_first_read_creates_with_waypoints(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    view = get_race_view(repo, garmin, goal.id)
    assert view.settings.aid_stations[0].name == "Ravito Col"
    assert view.settings.aid_stations[0].kind == "complet"
    assert view.settings.aid_stations[0].stop_min == 3
    assert view.basis_date == garmin.today()
    assert view.goal_type == "trail"
    assert view.profile and len(view.profile) <= 500
    get_race_view(repo, garmin, goal.id)
    assert garmin.metrics_reads == 1


def test_route_goal_has_no_stations(repo, coach_home, garmin):
    goal = make_goal(repo, garmin, kind="route")
    assert get_race_view(repo, garmin, goal.id).settings.aid_stations == []


def test_save_then_read(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    stations = [AidStation(km=7, name="B"), AidStation(km=3, name="A")]
    saved = save_settings(repo, garmin, goal.id, RaceSettings(aid_stations=stations))
    assert [s.name for s in saved.settings.aid_stations] == ["A", "B"]
    view = get_race_view(repo, garmin, goal.id)
    assert [s.name for s in view.settings.aid_stations] == ["A", "B"]


def test_station_beyond_gpx_distance_rejected(repo, coach_home, garmin):
    goal = make_goal(repo, garmin, distance_km=9)
    save_settings(repo, garmin, goal.id, RaceSettings(aid_stations=[AidStation(km=9.5, name="X")]))
    with pytest.raises(CoachError, match="distance"):
        save_settings(repo, garmin, goal.id, RaceSettings(aid_stations=[AidStation(km=10.5, name="X")]))


def test_target_below_stops_rejected(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    set_target(repo, goal, 60)
    settings = RaceSettings(aid_stations=[AidStation(km=5, name="X", stop_min=3)])
    with pytest.raises(CoachError, match="arrêts"):
        save_settings(repo, garmin, goal.id, settings)


def test_refresh_updates_basis(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    before = get_race_view(repo, garmin, goal.id).plan.reference_time_s  # sans temps visé : repli sur la prédiction
    garmin._metrics = Metrics(hr_max=190, hr_rest=50, pred_10k_s=2400)
    after = refresh_basis(repo, garmin, goal.id).plan.reference_time_s
    assert after != before


def test_reimport_replaces_stations(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    save_settings(repo, garmin, goal.id, RaceSettings(aid_stations=[AidStation(km=2, name="Perso")]))
    view = reimport_stations(repo, garmin, goal.id)
    assert [s.name for s in view.settings.aid_stations] == ["Ravito Col"]


def test_missing_gpx_file_warns(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    _drop_gpx(repo, goal)
    view = get_race_view(repo, garmin, goal.id)
    assert "Fichier GPX introuvable : découpage sans profil" in view.plan.warnings
    assert view.profile is None


def test_archived_goal_rejected(repo, coach_home, garmin):
    first = make_goal(repo, garmin)
    remove_goal(repo, garmin, first.id)
    with pytest.raises(GoalError):
        get_race_view(repo, garmin, first.id)


def test_race_plan_for_none_without_strategy(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert race_plan_for(repo, goal, garmin.today()) is None
    get_race_view(repo, garmin, goal.id)
    assert race_plan_for(repo, goal, garmin.today()) is not None


def test_export_schedules_on_race_day(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    view = export_race(repo, garmin, goal.id)
    assert view.workout_id in garmin.workouts
    assert garmin.schedules[next(iter(garmin.schedules))] == (view.workout_id, goal.race_date)
    assert garmin.workouts[view.workout_id]["workoutName"] == "Jour J – 10 km"
    assert view.export_error is None


def test_reexport_replaces_old(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    first = export_race(repo, garmin, goal.id)
    second = export_race(repo, garmin, goal.id)
    assert second.workout_id != first.workout_id
    assert list(garmin.workouts) == [second.workout_id]
    assert len(garmin.schedules) == 1


def test_reexport_old_already_deleted(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    first = export_race(repo, garmin, goal.id)
    garmin.fail_on = {"delete_workout"}
    second = export_race(repo, garmin, goal.id)
    assert repo.race_strategy(goal.id).pending_old_workout_id == first.workout_id
    garmin.fail_on = set()
    third = export_race(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    assert strategy.pending_old_workout_id is None and strategy.pending_old_schedule_id is None
    assert list(garmin.workouts) == [third.workout_id] and second.workout_id not in garmin.workouts


def test_export_failure_keeps_old(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    first = export_race(repo, garmin, goal.id)
    garmin.fail_on = {"upload_workout"}
    with pytest.raises(GarminUnavailable):
        export_race(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    assert strategy.export_error and strategy.garmin_workout_id == first.workout_id
    assert list(garmin.workouts) == [first.workout_id]


def test_export_without_reference_time(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    garmin._metrics = Metrics(hr_max=190, hr_rest=50)
    refresh_basis(repo, garmin, goal.id)
    with pytest.raises(CoachError, match="Pas de temps de référence"):
        export_race(repo, garmin, goal.id)


def test_race_line_for_prompt(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert race_line_for_prompt(repo, goal, garmin.today()) is None
    get_race_view(repo, garmin, goal.id)
    assert race_line_for_prompt(repo, goal, garmin.today()).startswith("Stratégie jour J")


def test_race_line_for_prompt_ignores_broken_strategy(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    strategy.settings_json = RaceSettings(aid_stations=[AidStation(km=5, name="X", stop_min=3)]).model_dump_json()
    repo.update(strategy)
    goal = set_target(repo, goal, 60)
    with pytest.raises(CoachError):
        race_plan_for(repo, goal, garmin.today())
    assert race_line_for_prompt(repo, goal, garmin.today()) is None


LONG_NAME = "Ravitaillement complet - Refuge de la Croix du Bonhomme (barriere 14h30)"


def test_long_waypoint_name_truncated(repo, coach_home, garmin):
    gpx = (FIXTURES / "trail_wpt.gpx").read_bytes().replace(b"Ravito Col", LONG_NAME.encode())
    data = GoalInput(type="trail", distance_km=10, d_plus_m=300, race_date=date(2027, 2, 7),
                     sessions_per_week=3, gpx=gpx)
    goal = add_goal(repo, garmin, data)[0]
    assert get_race_view(repo, garmin, goal.id).settings.aid_stations[0].name == LONG_NAME[:60]
    assert reimport_stations(repo, garmin, goal.id).settings.aid_stations[0].name == LONG_NAME[:60]


def test_station_beyond_distance_message_in_french(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    with pytest.raises(CoachError) as exc:
        save_settings(repo, garmin, goal.id, RaceSettings(aid_stations=[AidStation(km=10.5, name="X")]))
    assert "(km 10,5)" in str(exc.value) and "(10,01 km)" in str(exc.value)


def test_station_beyond_distance_ignored_on_read(repo, coach_home, garmin):
    goal = make_goal(repo, garmin, distance_km=9)
    save_settings(repo, garmin, goal.id, RaceSettings(aid_stations=[AidStation(km=9.5, name="X")]))
    _drop_gpx(repo, goal)
    view = get_race_view(repo, garmin, goal.id)
    assert "Ravito « X » au-delà de la distance : ignoré" in view.plan.warnings
    assert view.plan.aid_passages == [] and [s.name for s in view.settings.aid_stations] == ["X"]
    with pytest.raises(CoachError, match="dépasse"):
        save_settings(repo, garmin, goal.id, view.settings)


def test_export_stale_after_changes(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert get_race_view(repo, garmin, goal.id).export_stale is False
    view = export_race(repo, garmin, goal.id)
    assert view.export_stale is False
    assert get_race_view(repo, garmin, goal.id).export_stale is False
    assert save_settings(repo, garmin, goal.id, view.settings).export_stale is False  # réglages identiques
    assert save_settings(repo, garmin, goal.id, RaceSettings(start_time="07:00")).export_stale is True
    assert export_race(repo, garmin, goal.id).export_stale is False
    garmin._metrics = Metrics(hr_max=190, hr_rest=50, pred_10k_s=2400)
    assert refresh_basis(repo, garmin, goal.id).export_stale is True


def test_view_uses_goal_target(repo, coach_home, garmin):
    goal = set_target(repo, make_goal(repo, garmin), 3600, "claude")
    view = get_race_view(repo, garmin, goal.id)
    assert view.plan.target_time_s == 3600 and view.plan.reference_time_s == 3600
    assert (view.target_time_s, view.target_source) == (3600, "claude")


def test_old_settings_with_target_still_load(repo, coach_home, garmin):
    goal = set_target(repo, make_goal(repo, garmin), 3600)
    get_race_view(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    strategy.settings_json = '{"target_time_s": 999, "start_time": "08:00"}'
    repo.update(strategy)
    view = get_race_view(repo, garmin, goal.id)
    assert view.plan.target_time_s == 3600 and view.target_time_s == 3600


def test_export_stale_after_goal_date_change(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert export_race(repo, garmin, goal.id).export_stale is False
    goal.race_date += timedelta(days=7)
    repo.update(goal)
    assert get_race_view(repo, garmin, goal.id).export_stale is True


def test_export_stale_after_goal_target_change(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert export_race(repo, garmin, goal.id).export_stale is False
    set_target(repo, goal, 3600)
    assert get_race_view(repo, garmin, goal.id).export_stale is True


def test_withdraw_race_removes_exported_workout(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    view = export_race(repo, garmin, goal.id)
    withdraw_race(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    assert (strategy.garmin_workout_id, strategy.garmin_schedule_id) == (None, None)
    assert view.workout_id not in garmin.workouts and garmin.schedules == {}
    withdraw_race(repo, garmin, goal.id)  # plus rien à retirer : aucun appel Garmin
    assert garmin.calls.count("unschedule") == 1


def test_withdraw_race_garmin_error_raises(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    view = export_race(repo, garmin, goal.id)
    garmin.fail_on = {"delete_workout"}
    with pytest.raises(GarminUnavailable):
        withdraw_race(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    # la planification est retirée, le workout reste à supprimer
    assert (strategy.garmin_workout_id, strategy.garmin_schedule_id) == (view.workout_id, None)


def test_race_strategy_reads_gpx_from_db(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert repo.gpx(goal.id) is not None
    view = get_race_view(repo, garmin, goal.id)
    assert view.profile is not None
    assert [s.name for s in view.settings.aid_stations] == ["Ravito Col"]


def test_view_has_guide(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    view = get_race_view(repo, garmin, goal.id)
    assert view.guide.band
    assert view.guide.phases


def test_snapshot_written_once(repo, coach_home, garmin, monkeypatch):
    goal = make_goal(repo, garmin)
    view = get_race_view(repo, garmin, goal.id)
    stored = repo.race_strategy(goal.id)
    assert stored.view_json and stored.view_updated_at is not None
    assert "updated_at" not in json.loads(stored.view_json)
    assert view.updated_at == stored.view_updated_at
    calls = []
    real_update = repo.update
    monkeypatch.setattr(repo, "update", lambda obj: calls.append(obj) or real_update(obj))
    again = get_race_view(repo, garmin, goal.id)
    assert calls == []
    assert again.updated_at == stored.view_updated_at


def test_snapshot_rewritten_when_settings_change(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    before = repo.race_strategy(goal.id).view_json
    save_settings(repo, garmin, goal.id, RaceSettings(start_time="09:30"))
    assert repo.race_strategy(goal.id).view_json != before


def test_snapshot_write_failure_does_not_break_read(repo, coach_home, garmin, monkeypatch, caplog):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    strategy = repo.race_strategy(goal.id)
    settings = RaceSettings.model_validate_json(strategy.settings_json).model_copy(update={"start_time": "09:30"})
    strategy.settings_json = settings.model_dump_json()
    repo.update(strategy)  # la copie stockée ne correspond plus : la prochaine lecture doit l'écrire
    calls = []

    def failing(obj):
        calls.append(obj)
        raise RuntimeError("base indisponible")

    monkeypatch.setattr(repo, "update", failing)
    with caplog.at_level("ERROR"):
        view = get_race_view(repo, garmin, goal.id)
    assert len(calls) == 1
    assert "copie de la vue Jour J" in caplog.text
    assert view.settings.start_time == "09:30"


def test_new_strategy_nutrition_is_none(repo, coach_home, garmin):
    goal = make_goal(repo, garmin, kind="route")
    view = get_race_view(repo, garmin, goal.id)
    assert view.settings.carbs_g_h is None and view.settings.water_ml_h is None


def test_refresh_snapshot_without_strategy_is_noop(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    refresh_snapshot(repo, goal, garmin.today())
    assert repo.race_strategy(goal.id) is None
    assert garmin.metrics_reads == 0


def test_refresh_snapshot_updates_changed_copy(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    goal.race_date = date(2027, 3, 7)
    goal = repo.update(goal)
    refresh_snapshot(repo, goal, garmin.today())
    assert json.loads(repo.race_strategy(goal.id).view_json)["race_date"] == "2027-03-07"


def test_export_road_without_gpx_uses_phases(repo, coach_home, garmin):
    goal = make_goal(repo, garmin, kind="route", gpx=None)
    set_target(repo, goal, 3000)
    view = export_race(repo, garmin, goal.id)
    steps = garmin.workouts[view.workout_id]["workoutSegments"][0]["workoutSteps"]
    assert len(steps) == len(view.guide.phases) == 3
    assert sum(s["endConditionValue"] for s in steps) == 10000


def test_export_trail_keeps_segments(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    view = export_race(repo, garmin, goal.id)
    steps = garmin.workouts[view.workout_id]["workoutSegments"][0]["workoutSteps"]
    assert len(steps) == len(view.plan.segments)


def test_export_road_one_km_has_no_empty_step(repo, coach_home, garmin):
    goal = make_goal(repo, garmin, kind="route", distance_km=1, gpx=None)
    set_target(repo, goal, 300)
    view = export_race(repo, garmin, goal.id)
    steps = garmin.workouts[view.workout_id]["workoutSegments"][0]["workoutSteps"]
    assert steps and all(s["endConditionValue"] > 0 for s in steps)
    assert sum(s["endConditionValue"] for s in steps) == 1000


def test_export_unpaced_phases_is_a_coach_error(repo, coach_home, garmin, monkeypatch):
    import coach.services.race_strategy as rs

    def _no_pace(guide, *, name):
        raise ValueError("Pas de temps de référence : saisis un temps visé")

    monkeypatch.setattr(rs, "race_phases_to_workout_json", _no_pace)
    goal = make_goal(repo, garmin, kind="route", gpx=None)
    set_target(repo, goal, 3000)
    with pytest.raises(CoachError, match="montre"):
        export_race(repo, garmin, goal.id)


def add_snapshot(repo, garmin, hr_rest=50, zones_json=None):
    zones = Zones(pace=None, hr=hr_zones(190, hr_rest), source=["karvonen"])
    return repo.add(
        AthleteSnapshot(
            date=garmin.today(), hr_max=190, hr_rest=hr_rest, zones_json=zones_json or zones.model_dump_json()
        )
    )


def basis(repo, goal):
    return RaceBasis.model_validate_json(repo.race_strategy(goal.id).basis_json)


def test_basis_takes_hr_zones_from_snapshot_when_garmin_rest_missing(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    add_snapshot(repo, garmin, hr_rest=50)
    garmin._metrics = Metrics(hr_max=190, hr_rest=None, pred_10k_s=2880)
    get_race_view(repo, garmin, goal.id)
    assert basis(repo, goal).hr == hr_zones(190, 50)


def test_snapshot_zones_win_over_garmin_rest(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    add_snapshot(repo, garmin, hr_rest=45)  # ex. saisie manuelle
    get_race_view(repo, garmin, goal.id)  # Garmin donne 50
    assert basis(repo, goal).hr == hr_zones(190, 45)


def test_refresh_basis_uses_snapshot_when_garmin_rest_missing(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    get_race_view(repo, garmin, goal.id)
    add_snapshot(repo, garmin, hr_rest=48)
    garmin._metrics = Metrics(hr_max=190, hr_rest=None, pred_10k_s=2400)
    refresh_basis(repo, garmin, goal.id)
    assert basis(repo, goal).hr == hr_zones(190, 48)
    assert basis(repo, goal).pred_10k_s == 2400


def test_basis_without_snapshot_and_garmin_rest_keeps_error(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    assert repo.latest_snapshot() is None
    garmin._metrics = Metrics(hr_max=190, hr_rest=None)
    with pytest.raises(CoachError, match="FC repos inconnue : synchronise ta montre avec Garmin Connect"):
        get_race_view(repo, garmin, goal.id)


def test_unreadable_snapshot_zones_fall_back_on_garmin(repo, coach_home, garmin):
    goal = make_goal(repo, garmin)
    add_snapshot(repo, garmin, zones_json="pas du json")
    get_race_view(repo, garmin, goal.id)  # Garmin : hr_rest=50
    assert basis(repo, goal).hr == hr_zones(190, 50)
