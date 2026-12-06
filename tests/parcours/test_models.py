import pytest
from pydantic import ValidationError

from coach.parcours.models import (
    ElevationGoal,
    LatLon,
    RouteRequest,
    ZoneUnavailable,
)
from coach.services import CoachError

P = LatLon(lat=45.0, lon=2.0)


def test_loop_requires_distance_in_range():
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=None)
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=2.9)
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=60.1)
    assert RouteRequest(kind="loop", start=P, distance_km=12).count == 5


def test_a_to_b_requires_end_and_limits_span():
    with pytest.raises(ValidationError):
        RouteRequest(kind="a_to_b", start=P)
    far = LatLon(lat=P.lat + 0.5, lon=P.lon)  # ≈ 55 km → × 1,5 > 60
    with pytest.raises(ValidationError):
        RouteRequest(kind="a_to_b", start=P, end=far)
    near = LatLon(lat=P.lat + 0.1, lon=P.lon)
    assert RouteRequest(kind="a_to_b", start=P, end=near).end == near


def test_target_elevation_requires_value():
    with pytest.raises(ValidationError):
        ElevationGoal(mode="target")
    with pytest.raises(ValidationError):
        ElevationGoal(mode="target", d_plus_m=-1)
    assert ElevationGoal(mode="target", d_plus_m=300).d_plus_m == 300


def test_count_and_coordinates_bounds():
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=12, count=0)
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=12, count=6)
    with pytest.raises(ValidationError):
        LatLon(lat=91, lon=0)


def test_parcours_error_is_coach_error():
    assert issubclass(ZoneUnavailable, CoachError)


def test_pois_defaults_to_false():
    assert RouteRequest(kind="loop", start=P, distance_km=10).pois is False
    assert RouteRequest(kind="loop", start=P, distance_km=10, pois=True).pois is True
