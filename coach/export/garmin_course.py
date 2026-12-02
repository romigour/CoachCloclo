"""Trace GPX -> parcours (course) Garmin Connect, à suivre en navigation sur la montre.

Champs validés par un envoi réel le 2026-12-02 : voir
`docs/superpowers/specs/2026-12-02-export-parcours-montre-design.md`.
"""

import gpxpy

from coach.analysis.gpx import analyze_gpx

NAME_MAX = 60  # limite exacte de Garmin inconnue
_RUNNING = 1
_PRIVATE = 2
_SOURCE = 3
_WGS84 = "WGS84"
_FALSE = (
    "favorite", "hasPaceBand", "hasPowerGuide", "hasTurnDetectionDisabled",
    "includeLaps", "openStreetMap", "matchedToSegments",
)  # fmt: skip
_NONE = (
    "courseId", "description", "userProfilePk", "userGroupPk", "firstName", "lastName",
    "displayName", "geoRoutePk", "sourcePk", "elapsedSeconds", "speedMeterPerSecond",
    "createDate", "updateDate", "virtualPartnerId", "consumer", "cutoffDuration",
    "startNote", "finishNote", "hasShareableEvent", "elevationSource",
)  # fmt: skip


def gpx_to_course(gpx_text: str, name: str) -> dict:
    """Parcours Garmin complet d'une trace ; lève `GpxError` si le GPX est illisible."""
    summary = analyze_gpx(gpx_text.encode())  # D+/D− identiques à l'écran ; valide le fichier
    raw = [p for t in gpxpy.parse(gpx_text).tracks for s in t.segments for p in s.points]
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
        "coursePoints": [],
        "geoPoints": points,
    }
