"""Conversion d'une séance planifiée en JSON de workout Garmin Connect."""

from itertools import count
from typing import NamedTuple, get_args

from pydantic import BaseModel

from coach.analysis.race_guide import RaceGuide
from coach.analysis.race_plan import RacePlan, Segment
from coach.analysis.zones import HrZoneName, PaceZoneName, Zones
from coach.llm.schemas import RepeatSpec, SessionSpec, StepSpec

_PACE_ZONES = frozenset(get_args(PaceZoneName))

_SPORT_RUNNING = {"sportTypeId": 1, "sportTypeKey": "running"}
_SPORT_CYCLING = {"sportTypeId": 2, "sportTypeKey": "cycling"}
_STEP_TYPES = {
    "warmup": {"stepTypeId": 1, "stepTypeKey": "warmup"},
    "cooldown": {"stepTypeId": 2, "stepTypeKey": "cooldown"},
    "active": {"stepTypeId": 3, "stepTypeKey": "interval"},
    "recovery": {"stepTypeId": 4, "stepTypeKey": "recovery"},
}
_REPEAT_TYPE = {"stepTypeId": 6, "stepTypeKey": "repeat"}
_END_TIME = {"conditionTypeId": 2, "conditionTypeKey": "time"}
_END_DISTANCE = {"conditionTypeId": 3, "conditionTypeKey": "distance"}
_END_LAP = {"conditionTypeId": 1, "conditionTypeKey": "lap.button"}
_END_ITERATIONS = {"conditionTypeId": 7, "conditionTypeKey": "iterations"}
_TARGET_NONE = {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target"}
_TARGET_HR = {"workoutTargetTypeId": 4, "workoutTargetTypeKey": "heart.rate.zone"}
_TARGET_PACE = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone"}


def _target(zone: str | None, zones: Zones) -> dict:
    if zone is None:
        return {"targetType": dict(_TARGET_NONE)}
    if zone in _PACE_ZONES:
        if zones.pace is None:
            raise ValueError(f"Zone d'allure « {zone} » demandée mais aucune allure disponible")
        fast, slow = zones.pace[zone]
        # Garmin attend des m/s, borne lente (vitesse la plus basse) en premier.
        return {
            "targetType": dict(_TARGET_PACE),
            "targetValueOne": 1000 / slow,
            "targetValueTwo": 1000 / fast,
        }
    low, high = zones.hr[zone]
    return {"targetType": dict(_TARGET_HR), "targetValueOne": low, "targetValueTwo": high}


def _planned_note(step: StepSpec) -> str:
    """Repère d'une étape terminée au bouton Lap : « Prévu : 1 min 15 en Z1 »."""
    if step.distance_m is not None:
        volume = f"{step.distance_m} m"
    else:
        minutes, seconds = divmod(step.duration_s, 60)
        if not minutes:
            volume = f"{seconds} s"
        else:
            volume = f"{minutes} min" + (f" {seconds:02d}" if seconds else "")
    return f"Prévu : {volume}" + (f" en {step.zone}" if step.zone else "")


def _step(step: StepSpec, order: int, zones: Zones, *, lap: bool = False) -> dict:
    """`lap` : échauffement et récups se terminent au bouton Lap (la durée prévue passe en note)."""
    if lap and step.kind in ("warmup", "recovery"):
        end = {"endCondition": dict(_END_LAP), "description": _planned_note(step)}
    elif step.duration_s is not None:
        end = {"endCondition": dict(_END_TIME), "endConditionValue": step.duration_s}
    else:
        end = {"endCondition": dict(_END_DISTANCE), "endConditionValue": step.distance_m}
    return {
        "type": "ExecutableStepDTO",
        "stepOrder": order,
        "stepType": dict(_STEP_TYPES[step.kind]),
        **end,
        **_target(step.zone, zones),
    }


class FlatStep(BaseModel):
    """Étape exécutable dépliée (une entrée par itération de répétition)."""

    group: int  # rang (1-based) de l'élément de premier niveau dans spec.steps
    iteration: int | None  # 1..repeat pour une étape de répétition, None sinon
    position: int  # rang (0-based) de l'étape dans son groupe de répétition, 0 sinon
    step: StepSpec
    step_order: int  # rang (1-based) de l'étape dans l'ordre FIT, comme `LapSummary.step_order`


class _Numbered(NamedTuple):
    item: StepSpec | RepeatSpec
    order: int
    children: "list[_Numbered]"  # vide pour une étape simple


def _number_steps(items: list[StepSpec | RepeatSpec]) -> list[_Numbered]:
    """Numérote les éléments pour l'export Garmin (`stepOrder`, groupe avant ses enfants)."""
    orders = count(1)

    def number(item: StepSpec | RepeatSpec) -> _Numbered:
        order = next(orders)  # le groupe précède ses enfants
        children = [number(s) for s in item.steps] if isinstance(item, RepeatSpec) else []
        return _Numbered(item, order, children)

    return [number(i) for i in items]


def flat_steps(spec: SessionSpec) -> list[FlatStep]:
    """Déplie les répétitions ; les enfants gardent le même `step_order` à chaque itération.

    Numérotation du fichier FIT (celle des tours d'une activité) : un groupe de répétition occupe un
    rang *après* ses enfants, contrairement au `stepOrder` de l'export qui le place avant.
    """
    flat: list[FlatStep] = []
    orders = count(1)
    for group, item in enumerate(spec.steps, start=1):
        if isinstance(item, RepeatSpec):
            children = [(child, next(orders)) for child in item.steps]
            next(orders)  # rang du groupe lui-même
            for iteration in range(1, item.repeat + 1):
                for position, (child, order) in enumerate(children):
                    flat.append(
                        FlatStep(
                            group=group,
                            iteration=iteration,
                            position=position,
                            step=child,
                            step_order=order,
                        )
                    )
        else:
            flat.append(
                FlatStep(
                    group=group, iteration=None, position=0, step=item, step_order=next(orders)
                )
            )
    return flat


def session_to_workout_json(
    session: SessionSpec, zones: Zones, *, name: str, lap_manual: bool = False
) -> dict:
    """Construit le dict de workout prêt pour `Garmin.upload_workout`.

    `lap_manual` : sur une séance avec répétitions, l'échauffement et les récups se terminent au bouton
    Lap ; sans répétition, l'option est ignorée.
    """
    lap = lap_manual and any(isinstance(s, RepeatSpec) for s in session.steps)

    def convert(node: _Numbered) -> dict:
        if isinstance(node.item, RepeatSpec):
            return {
                "type": "RepeatGroupDTO",
                "stepOrder": node.order,
                "stepType": dict(_REPEAT_TYPE),
                "numberOfIterations": node.item.repeat,
                "endCondition": dict(_END_ITERATIONS),
                "endConditionValue": node.item.repeat,
                "workoutSteps": [convert(c) for c in node.children],
            }
        return _step(node.item, node.order, zones, lap=lap)

    sport = _SPORT_CYCLING if session.sport == "bike" else _SPORT_RUNNING
    return {
        "workoutName": name,
        "sportType": dict(sport),
        "workoutSegments": [
            {
                "segmentOrder": 1,
                "sportType": dict(sport),
                "workoutSteps": [convert(n) for n in _number_steps(session.steps)],
            }
        ],
    }


def _race_description(seg: Segment) -> str:
    d_plus = f" +{seg.d_plus_m} m" if seg.d_plus_m else ""
    minutes = round(seg.time_s / 60)
    duration = f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"
    return f"{seg.kind.capitalize()}{d_plus} – viser {duration}"


def _race_target(seg: Segment) -> dict:
    if seg.target_low is None or seg.target_high is None:
        return {"targetType": dict(_TARGET_NONE)}
    if seg.target_kind == "pace":
        # m/s, borne lente (vitesse la plus basse) en premier.
        return {
            "targetType": dict(_TARGET_PACE),
            "targetValueOne": 1000 / seg.target_high,
            "targetValueTwo": 1000 / seg.target_low,
        }
    return {"targetType": dict(_TARGET_HR), "targetValueOne": seg.target_low, "targetValueTwo": seg.target_high}


def race_to_workout_json(plan: RacePlan, *, name: str) -> dict:
    """Workout du jour J : une étape à la distance par segment du plan de course."""
    if plan.reference_time_s is None:
        raise ValueError("Pas de temps de référence : saisis un temps visé")
    steps = [
        {
            "type": "ExecutableStepDTO",
            "stepOrder": i,
            "stepType": dict(_STEP_TYPES["active"]),
            "endCondition": dict(_END_DISTANCE),
            "endConditionValue": round((seg.end_km - seg.start_km) * 1000),
            "description": _race_description(seg),
            **_race_target(seg),
        }
        for i, seg in enumerate(plan.segments, start=1)
    ]
    return {
        "workoutName": name,
        "sportType": dict(_SPORT_RUNNING),
        "workoutSegments": [{"segmentOrder": 1, "sportType": dict(_SPORT_RUNNING), "workoutSteps": steps}],
    }


def _mmss(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def race_phases_to_workout_json(guide: RaceGuide, *, name: str) -> dict:
    """Workout du jour J d'une course sur route sans profil : une étape à la distance par phase du guide."""
    if guide.reference_time_s is None or any(
        p.pace_low_s_km is None or p.pace_high_s_km is None for p in guide.phases
    ):
        raise ValueError("Pas de temps de référence : saisis un temps visé")
    steps = [
        {
            "type": "ExecutableStepDTO",
            "stepOrder": i,
            "stepType": dict(_STEP_TYPES["active"]),
            "endCondition": dict(_END_DISTANCE),
            "endConditionValue": round((ph.end_km - ph.start_km) * 1000),
            "description": f"{ph.name} – {_mmss(ph.pace_low_s_km)}–{_mmss(ph.pace_high_s_km)} /km",
            "targetType": dict(_TARGET_PACE),
            # m/s, borne lente (vitesse la plus basse) en premier.
            "targetValueOne": 1000 / ph.pace_high_s_km,
            "targetValueTwo": 1000 / ph.pace_low_s_km,
        }
        for i, ph in enumerate(guide.phases, start=1)
    ]
    return {
        "workoutName": name,
        "sportType": dict(_SPORT_RUNNING),
        "workoutSegments": [{"segmentOrder": 1, "sportType": dict(_SPORT_RUNNING), "workoutSteps": steps}],
    }
