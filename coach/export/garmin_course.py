"""Trace GPX -> parcours (course) Garmin Connect, à suivre en navigation sur la montre.

Champs du parcours validés par un envoi réel le 2026-12-02 : voir
`docs/superpowers/specs/2026-12-02-export-parcours-montre-design.md`.

Points remarquables (`coursePoints`), un par `<wpt>` du GPX à moins de
POINT_MAX_OFF_TRACK_M de la trace :
- champs envoyés : `name`, `coursePointType`, `lat`, `lon`, `distance` (distance cumulée
  du point de trace le plus proche, même calcul que `geoPoints`), `elevation` (0),
  `timestamp` (0), et à None les champs de `_POINT_NONE` ;
- type `GENERIC` validé par un envoi réel le 2026-12-07 (point affiché sur la montre) ;
  `SUMMIT` (catégorie sommet) envoyé mais pas encore validé ;
- noms coupés à POINT_NAME_MAX (15) caractères, longueur conservée par Garmin ;
- refus de Garmin (statut 4xx, `GarminRejected`) : le parcours est renvoyé une fois
  sans points remarquables (`with_points=False`, voir `services.parcours.send_course`).
"""

import gpxpy

from coach.analysis.gpx import analyze_gpx
from coach.parcours.poi import CATEGORIES

NAME_MAX = 60  # limite exacte de Garmin inconnue
_RUNNING = 1
_PRIVATE = 2
_SOURCE = 3
_WGS84 = "WGS84"
_FALSE = (
    "favorite", "hasPaceBand", "hasPowerGuide", "hasTurnDetectionDisabled",
    "includeLaps", "openStreetMap", "matchedToSegments",
)  # fmt: skip
POINT_NAME_MAX = 15  # longueur conservée par Garmin (relevé sur un parcours réel)
POINT_MAX_OFF_TRACK_M = 200.0  # un <wpt> plus loin de la trace n'est pas envoyé
_SUMMIT_LABEL = CATEGORIES["peak"][0]
_POINT_NONE = (
    "coursePointId", "coursePk", "derivedElevation", "createdDate", "modifiedDate", "uuid",
    "note", "cutoffDuration", "restDuration", "cutoffTimeOfDay",
)  # fmt: skip
_NONE = (
    "courseId", "description", "userProfilePk", "userGroupPk", "firstName", "lastName",
    "displayName", "geoRoutePk", "sourcePk", "elapsedSeconds", "speedMeterPerSecond",
    "createDate", "updateDate", "virtualPartnerId", "consumer", "cutoffDuration",
    "startNote", "finishNote", "hasShareableEvent", "elevationSource",
)  # fmt: skip


def _course_points(waypoints: list, raw: list, points: list[dict]) -> list[dict]:
    """Points remarquables : un par `<wpt>` à moins de 200 m de la trace, placé à la distance cumulée
    du point de trace le plus proche, du départ à l'arrivée."""
    out: list[dict] = []
    for w in waypoints:
        gaps = [gpxpy.geo.distance(w.latitude, w.longitude, None, p.latitude, p.longitude, None) for p in raw]
        nearest = min(range(len(raw)), key=gaps.__getitem__)
        if gaps[nearest] > POINT_MAX_OFF_TRACK_M:
            continue
        out.append(
            {
                **dict.fromkeys(_POINT_NONE),
                "name": (w.name or "")[:POINT_NAME_MAX],
                "coursePointType": "SUMMIT" if w.type == _SUMMIT_LABEL else "GENERIC",
                "lat": w.latitude,
                "lon": w.longitude,
                "distance": points[nearest]["distance"],
                "elevation": 0.0,
                "timestamp": 0,
            }
        )
    return sorted(out, key=lambda c: c["distance"])


def gpx_to_course(gpx_text: str, name: str, with_points: bool = True) -> dict:
    """Parcours Garmin complet d'une trace ; lève `GpxError` si le GPX est illisible.
    `with_points=False` n'envoie pas les points remarquables (`<wpt>`)."""
    summary = analyze_gpx(gpx_text.encode())  # D+/D− identiques à l'écran ; valide le fichier
    parsed = gpxpy.parse(gpx_text)
    raw = [p for t in parsed.tracks for s in t.segments for p in s.points]
    points: list[dict] = []
    dist = 0.0
    for i, p in enumerate(raw):
        if i:
            # même formule que `analyze_gpx` : la distance affichée à l'écran
            a = raw[i - 1]
            dist += gpxpy.geo.distance(a.latitude, a.longitude, None, p.latitude, p.longitude, None)
        points.append(
            {
                "latitude": p.latitude,
                "longitude": p.longitude,
                "elevation": p.elevation,
                "distance": round(dist, 2),
                "timestamp": None,
            }
        )
    total = points[-1]["distance"]
    lats = [p["latitude"] for p in points]
    lons = [p["longitude"] for p in points]
    return {
        **dict.fromkeys(_NONE),
        **dict.fromkeys(_FALSE, False),
        "courseName": name,
        "activityTypePk": _RUNNING,
        "rulePK": _PRIVATE,
        "sourceTypeId": _SOURCE,
        "coordinateSystem": _WGS84,
        "originalCoordinateSystem": _WGS84,
        "targetCoordinateSystem": _WGS84,
        "distanceMeter": total,
        "elevationGainMeter": float(summary.d_plus_m or 0),
        "elevationLossMeter": float(summary.d_minus_m or 0),
        "startPoint": dict(points[0]),
        "boundingBox": {
            "center": None,
            "lowerLeft": {"latitude": min(lats), "longitude": min(lons)},
            "upperRight": {"latitude": max(lats), "longitude": max(lons)},
            "lowerLeftLatIsSet": True,
            "lowerLeftLongIsSet": True,
            "upperRightLatIsSet": True,
            "upperRightLongIsSet": True,
        },
        "courseLines": [
            {
                "courseId": None,
                "sortOrder": 1,
                "numberOfPoints": len(points),
                "distanceInMeters": total,
                "bearing": 0.0,
                "points": None,
                "coordinateSystem": None,
                "originalCoordinateSystem": None,
            }
        ],
        "coursePoints": _course_points(parsed.waypoints, raw, points) if with_points else [],
        "geoPoints": points,
    }
