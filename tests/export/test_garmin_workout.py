import json
from pathlib import Path

import pytest

from coach.analysis.zones import compute_zones
from coach.export.garmin_workout import flat_steps, session_to_workout_json
from coach.llm.schemas import RepeatSpec, StepSpec
from tests.llm.factories import make_session

FIXTURES = Path(__file__).parent.parent / "fixtures" / "garmin"
ZONES = compute_zones(
    threshold_pace_s_km=240,
    pred_10k_s=None,
    hr_max=190,
    hr_rest=50,
)
INTERVALS_SESSION = make_session(
    type="VMA",
    target_kind="pace",
    steps=[
        StepSpec(kind="warmup", duration_s=900),
        RepeatSpec(
            repeat=6,
            steps=[
                StepSpec(kind="active", distance_m=400, zone="VMA"),
                StepSpec(kind="recovery", distance_m=200),
            ],
        ),
        StepSpec(kind="cooldown", duration_s=600),
    ],
)
EF_HR_SESSION = make_session(steps=[StepSpec(kind="active", duration_s=1800, zone="Z2")])


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def shape(steps: list[dict]) -> list[dict]:
    """Structure comparable : types et clés d'identifiants, sans les valeurs numériques."""
    out = []
    for s in steps:
        item = {
            "type": s["type"],
            "stepType": s["stepType"]["stepTypeKey"],
            "endCondition": s.get("endCondition", {}).get("conditionTypeKey"),
            "target": s.get("targetType", {}).get("workoutTargetTypeKey"),
            "iterations": s.get("numberOfIterations"),
        }
        if "workoutSteps" in s:
            item["steps"] = shape(s["workoutSteps"])
        out.append(item)
    return out


def first_active(workout: dict) -> dict:
    def walk(steps):
        for s in steps:
            if "workoutSteps" in s:
                yield from walk(s["workoutSteps"])
            elif s["stepType"]["stepTypeKey"] == "interval":
                yield s

    return next(walk(workout["workoutSegments"][0]["workoutSteps"]))


def test_intervals_match_reference_structure():
    out = session_to_workout_json(INTERVALS_SESSION, ZONES, name="S3 – VMA")
    ref = load_fixture("workout_intervals.json")
    assert shape(out["workoutSegments"][0]["workoutSteps"]) == shape(ref["workoutSegments"][0]["workoutSteps"])


def test_root_and_global_step_order():
    out = session_to_workout_json(INTERVALS_SESSION, ZONES, name="S3 – VMA")
    assert out["workoutName"] == "S3 – VMA"
    assert out["sportType"] == {"sportTypeId": 1, "sportTypeKey": "running"}
    assert len(out["workoutSegments"]) == 1 and out["workoutSegments"][0]["segmentOrder"] == 1
    steps = out["workoutSegments"][0]["workoutSteps"]
    assert steps[0]["stepOrder"] == 1
    assert steps[1]["stepOrder"] == 2
    assert [c["stepOrder"] for c in steps[1]["workoutSteps"]] == [3, 4]
    assert steps[2]["stepOrder"] == 5


def test_end_condition_values():
    steps = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x")["workoutSegments"][0]["workoutSteps"]
    assert steps[0]["endConditionValue"] == 900
    assert steps[1]["workoutSteps"][0]["endConditionValue"] == 400


def test_pace_target_in_m_per_s_slow_first():
    step = first_active(session_to_workout_json(INTERVALS_SESSION, ZONES, name="x"))
    assert step["targetValueOne"] == pytest.approx(1000 / 223, rel=1e-3)  # borne lente de VMA si T=240
    assert step["targetValueOne"] < step["targetValueTwo"]


def test_bike_session_uses_cycling_sport_type_at_both_levels():
    bike = make_session(sport="bike", steps=[StepSpec(kind="active", duration_s=3600, zone="Z2")])
    w = session_to_workout_json(bike, ZONES, name="x")
    cycling = {"sportTypeId": 2, "sportTypeKey": "cycling"}
    assert w["sportType"] == cycling
    assert w["workoutSegments"][0]["sportType"] == cycling
    step = first_active(w)
    assert step["targetType"]["workoutTargetTypeKey"] == "heart.rate.zone"
    assert (step["targetValueOne"], step["targetValueTwo"]) == ZONES.hr["Z2"]


def test_run_session_keeps_running_sport_type():
    w = session_to_workout_json(EF_HR_SESSION, ZONES, name="x")
    assert w["sportType"]["sportTypeKey"] == "running"
    assert w["workoutSegments"][0]["sportType"]["sportTypeKey"] == "running"


def test_hr_target_uses_bpm():
    step = first_active(session_to_workout_json(EF_HR_SESSION, ZONES, name="x"))
    assert step["targetType"] == {"workoutTargetTypeId": 4, "workoutTargetTypeKey": "heart.rate.zone"}
    assert (step["targetValueOne"], step["targetValueTwo"]) == ZONES.hr["Z2"]


def test_pace_zone_without_pace_zones_raises():
    zones = ZONES.model_copy(update={"pace": None})
    with pytest.raises(ValueError):
        session_to_workout_json(INTERVALS_SESSION, zones, name="x")


def _race_basis():
    from datetime import date

    from coach.analysis.race_plan import RaceBasis

    return RaceBasis(
        captured_on=date(2026, 11, 1),
        pred_5k_s=None,
        pred_10k_s=2880,
        pred_half_s=None,
        pred_marathon_s=None,
        threshold_pace_s_km=None,
        hr={"Z1": (100, 120), "Z2": (120, 140), "Z3": (140, 160), "Z4": (160, 175), "Z5": (175, 190)},
    )


def _race_plan(*, trail: bool):
    from datetime import date

    from coach.analysis.gpx import ProfilePoint
    from coach.analysis.race_plan import RaceSettings, build_race_plan

    basis = _race_basis()
    profile = None
    if trail:  # 1 km plat, 3 km à +10 %, 1 km plat
        profile = [ProfilePoint(km=0.0, ele_m=100.0)]
        for i in range(1, 101):
            km = i * 0.05
            profile.append(ProfilePoint(km=km, ele_m=100.0 + max(0.0, min(km, 4.0) - 1.0) * 100))
    return build_race_plan(
        distance_km=5 if trail else 10,
        trail=trail,
        profile=profile,
        basis=basis,
        settings=RaceSettings(),
        today=date(2026, 11, 2),
    )


def test_race_workout_steps():
    from coach.export.garmin_workout import race_to_workout_json

    route = race_to_workout_json(_race_plan(trail=False), name="Jour J – 10 km")
    steps = route["workoutSegments"][0]["workoutSteps"]
    assert route["workoutName"] == "Jour J – 10 km" and len(steps) == 10
    assert steps[0]["endConditionValue"] == 1000
    assert steps[0]["endCondition"]["conditionTypeKey"] == "distance"
    assert steps[0]["stepType"]["stepTypeKey"] == "interval"
    assert steps[0]["targetType"]["workoutTargetTypeKey"] == "pace.zone"
    assert steps[0]["targetValueOne"] == pytest.approx(1000 / 298)
    assert steps[0]["targetValueTwo"] == pytest.approx(1000 / 288)
    assert [s["stepOrder"] for s in steps] == list(range(1, 11))
    assert steps[0]["description"] == "Plat – viser 5 min"


def test_race_workout_trail_uses_heart_rate():
    from coach.export.garmin_workout import race_to_workout_json

    plan = _race_plan(trail=True)
    steps = race_to_workout_json(plan, name="x")["workoutSegments"][0]["workoutSteps"]
    climb = next(s for s, seg in zip(steps, plan.segments) if seg.kind == "montée")
    assert climb["targetType"]["workoutTargetTypeKey"] == "heart.rate.zone"
    assert climb["description"].startswith("Montée +")
    assert " m – viser " in climb["description"]


def test_race_workout_requires_reference_time():
    from coach.export.garmin_workout import race_to_workout_json

    plan = _race_plan(trail=False).model_copy(update={"reference_time_s": None})
    with pytest.raises(ValueError):
        race_to_workout_json(plan, name="x")


def test_race_workout_description_hours_beyond_60_min():
    from coach.export.garmin_workout import race_to_workout_json

    plan = _race_plan(trail=False)
    long = plan.segments[0].model_copy(update={"time_s": 95 * 60})
    short = plan.segments[1].model_copy(update={"time_s": 52 * 60})
    plan = plan.model_copy(update={"segments": [long, short]})
    steps = race_to_workout_json(plan, name="x")["workoutSegments"][0]["workoutSteps"]
    assert steps[0]["description"] == "Plat – viser 1 h 35"
    assert steps[1]["description"] == "Plat – viser 52 min"


def _flat_spec():
    return make_session(
        steps=[
            StepSpec(kind="warmup", duration_s=900),
            RepeatSpec(
                repeat=3,
                steps=[
                    StepSpec(kind="active", distance_m=400, zone="Z5"),
                    StepSpec(kind="recovery", distance_m=200),
                ],
            ),
            StepSpec(kind="cooldown", duration_s=600),
        ]
    )


def test_flat_steps_unrolls_repeats_in_fit_order():
    flat = flat_steps(_flat_spec())
    assert [f.step_order for f in flat] == [1, 2, 3, 2, 3, 2, 3, 5]
    assert [(f.group, f.iteration, f.position) for f in flat][:3] == [
        (1, None, 0),
        (2, 1, 0),
        (2, 1, 1),
    ]
    assert flat[-1].group == 3 and flat[-1].iteration is None


def test_flat_steps_numbers_several_repeats_in_fit_order():
    run = StepSpec(kind="active", duration_s=60)
    spec = make_session(steps=[RepeatSpec(repeat=2, steps=[run, run]), run, RepeatSpec(repeat=2, steps=[run]), run])
    # groupes aux rangs 3 et 6, après leurs enfants
    assert [f.step_order for f in flat_steps(spec)] == [1, 2, 1, 2, 4, 5, 5, 7]


def test_phases_workout_10k():
    from coach.analysis.race_guide import build_race_guide
    from coach.analysis.race_plan import RaceSettings
    from coach.export.garmin_workout import race_phases_to_workout_json

    plan = _race_plan(trail=False)
    basis = _race_basis()
    guide = build_race_guide(plan=plan, trail=False, settings=RaceSettings(), basis=basis)
    workout = race_phases_to_workout_json(guide, name="Jour J – 10 km")
    steps = workout["workoutSegments"][0]["workoutSteps"]
    assert workout["workoutName"] == "Jour J – 10 km"
    assert [s["endConditionValue"] for s in steps] == [1500, 7000, 1500]
    assert [s["stepOrder"] for s in steps] == [1, 2, 3]
    phase = guide.phases[0]
    assert steps[0]["targetType"]["workoutTargetTypeKey"] == "pace.zone"
    assert steps[0]["targetValueOne"] == pytest.approx(1000 / phase.pace_high_s_km)
    assert steps[0]["targetValueTwo"] == pytest.approx(1000 / phase.pace_low_s_km)
    low, high = phase.pace_low_s_km, phase.pace_high_s_km
    assert steps[0]["description"] == (
        f"{phase.name} – {low // 60}:{low % 60:02d}–{high // 60}:{high % 60:02d} /km"
    )


_LAP = {"conditionTypeId": 1, "conditionTypeKey": "lap.button"}


def _orders_and_targets(steps: list[dict]) -> list[tuple]:
    out = []
    for s in steps:
        out.append((s["stepOrder"], s.get("targetType"), s.get("targetValueOne"), s.get("targetValueTwo")))
        if "workoutSteps" in s:
            out += _orders_and_targets(s["workoutSteps"])
    return out


def test_lap_manual_ends_warmup_and_recovery_on_lap_button():
    w = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x", lap_manual=True)
    warmup, repeat, cooldown = w["workoutSegments"][0]["workoutSteps"]
    active, recovery = repeat["workoutSteps"]
    assert warmup["endCondition"] == _LAP and "endConditionValue" not in warmup
    assert recovery["endCondition"] == _LAP and "endConditionValue" not in recovery
    assert active["endCondition"]["conditionTypeKey"] == "distance" and active["endConditionValue"] == 400
    assert cooldown["endCondition"]["conditionTypeKey"] == "time" and cooldown["endConditionValue"] == 600
    assert warmup["description"] == "Prévu : 15 min"
    assert recovery["description"] == "Prévu : 200 m"
    assert "description" not in active and "description" not in cooldown


def test_lap_manual_keeps_step_orders_and_targets():
    plain = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x")
    lap = session_to_workout_json(INTERVALS_SESSION, ZONES, name="x", lap_manual=True)
    steps = lambda w: w["workoutSegments"][0]["workoutSteps"]  # noqa: E731
    assert _orders_and_targets(steps(lap)) == _orders_and_targets(steps(plain))


def test_lap_manual_ignored_without_repeat():
    assert session_to_workout_json(EF_HR_SESSION, ZONES, name="x", lap_manual=True) == session_to_workout_json(
        EF_HR_SESSION, ZONES, name="x"
    )


@pytest.mark.parametrize(
    ("step", "note"),
    [
        (StepSpec(kind="recovery", duration_s=75, zone="Z1"), "Prévu : 1 min 15 en Z1"),
        (StepSpec(kind="recovery", duration_s=45), "Prévu : 45 s"),
        (StepSpec(kind="warmup", duration_s=900, zone="Z2"), "Prévu : 15 min en Z2"),
        (StepSpec(kind="recovery", distance_m=200), "Prévu : 200 m"),
    ],
)
def test_lap_manual_note(step, note):
    session = make_session(steps=[RepeatSpec(repeat=2, steps=[StepSpec(kind="active", duration_s=45), step])])
    w = session_to_workout_json(session, ZONES, name="x", lap_manual=True)
    assert w["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"][1]["description"] == note
