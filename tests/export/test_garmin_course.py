import pytest

from coach.analysis.gpx import GpxError, analyze_gpx
from coach.export.garmin_course import gpx_to_course
from coach.parcours.trace import to_gpx

GPX = to_gpx([(48.0, 6.0, 200.0), (48.001, 6.0, 210.0), (48.002, 6.001, 205.0)], "x")


def test_course_fields():
    c = gpx_to_course(GPX, "Ma boucle")
    assert c["courseName"] == "Ma boucle"
    assert (c["activityTypePk"], c["rulePK"], c["sourceTypeId"]) == (1, 2, 3)
    assert c["coordinateSystem"] == c["originalCoordinateSystem"] == c["targetCoordinateSystem"] == "WGS84"
    assert c["courseId"] is None and c["coursePoints"] == []


def test_geo_points_cumulative_distance_and_elevation():
    pts = gpx_to_course(GPX, "x")["geoPoints"]
    assert [p["elevation"] for p in pts] == [200.0, 210.0, 205.0]
    assert pts[0]["distance"] == 0.0
    assert pts[1]["distance"] == pytest.approx(111.2, abs=0.5)
    assert all(p["timestamp"] is None for p in pts)


def test_totals_box_start_and_line():
    c = gpx_to_course(GPX, "x")
    pts = c["geoPoints"]
    assert c["distanceMeter"] == pytest.approx(pts[-1]["distance"], abs=0.01)
    s = analyze_gpx(GPX.encode())
    assert (round(c["elevationGainMeter"]), round(c["elevationLossMeter"])) == (s.d_plus_m, s.d_minus_m)
    assert c["startPoint"] == pts[0]
    assert c["boundingBox"]["lowerLeft"] == {"latitude": 48.0, "longitude": 6.0}
    assert c["boundingBox"]["upperRight"] == {"latitude": 48.002, "longitude": 6.001}
    assert c["courseLines"] == [
        {
            "courseId": None, "sortOrder": 1, "numberOfPoints": 3,
            "distanceInMeters": c["distanceMeter"], "bearing": 0.0, "points": None,
            "coordinateSystem": None, "originalCoordinateSystem": None,
        }
    ]  # fmt: skip


def test_invalid_gpx_raises():
    with pytest.raises(GpxError):
        gpx_to_course("<gpx/>", "x")


def test_distance_matches_the_screen_on_a_long_route():
    # ~26 km : l'écart entre deux formules de distance dépasserait 5 m
    pts = [(48.0 + 0.001 * i, 6.0 + 0.0005 * (i % 7), 200.0) for i in range(240)]
    long_gpx = to_gpx(pts, "x")
    c = gpx_to_course(long_gpx, "x")
    assert c["distanceMeter"] / 1000 == pytest.approx(analyze_gpx(long_gpx.encode()).distance_km, abs=0.005)
