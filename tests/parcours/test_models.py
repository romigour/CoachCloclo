import math

import pytest
from pydantic import ValidationError

from coach.parcours.geo import LocalProjection
from coach.parcours.models import (
    ClimbRef,
    ClimbsRequest,
    ElevationGoal,
    LatLon,
    RouteRequest,
    RouteResult,
    ZoneUnavailable,
    crow_tour_km,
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


# -- points de passage et direction --------------------------------------------------


def east(km: float, north_km: float = 0.0) -> LatLon:
    """Point à `km` à l'est et `north_km` au nord de P."""
    lat, lon = LocalProjection((P.lat, P.lon)).to_latlon(km * 1000, north_km * 1000)
    return LatLon(lat=lat, lon=lon)


def test_vias_and_direction_default_to_none():
    req = RouteRequest(kind="loop", start=P, distance_km=10)
    assert req.via == [] and req.direction is None


def test_at_most_ten_vias():
    points = [east(0.1 * i) for i in range(1, 12)]
    assert len(RouteRequest(kind="loop", start=P, distance_km=10, via=points[:10]).via) == 10
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=10, via=points)


def test_direction_is_refused_in_a_to_b():
    assert RouteRequest(kind="loop", start=P, distance_km=10, direction="no").direction == "no"
    with pytest.raises(ValidationError, match="Une direction ne vaut que pour une boucle"):
        RouteRequest(kind="a_to_b", start=P, end=east(5), direction="no")
    with pytest.raises(ValidationError):
        RouteRequest(kind="loop", start=P, distance_km=10, direction="nw")


def test_a_to_b_with_vias_counts_the_detour():
    RouteRequest(kind="a_to_b", start=P, end=east(5), via=[east(8)])
    with pytest.raises(ValidationError, match="Le trajet est trop long"):
        RouteRequest(kind="a_to_b", start=P, end=east(5), via=[east(25)])  # 45 km × 1,5


def test_crow_tour_takes_the_best_order():
    points = [east(3), east(1), east(2)]
    assert crow_tour_km(P, points, None) == pytest.approx(6, rel=1e-3)
    assert crow_tour_km(P, points, east(4)) == pytest.approx(4, rel=1e-3)
    assert crow_tour_km(P, [], None) == 0
    assert crow_tour_km(P, [], east(4)) == pytest.approx(4, rel=1e-3)


def test_crow_tour_of_ten_points_is_exact():
    # Points sur un cercle, saisis dans le désordre : le tour suit le cercle.
    ring = [east(math.cos(a) * 3, math.sin(a) * 3) for a in (i * math.pi / 5 for i in range(10))]
    mixed = [ring[i] for i in (3, 0, 7, 1, 9, 4, 2, 8, 6, 5)]
    side = 2 * 3 * math.sin(math.pi / 10)
    assert crow_tour_km(P, mixed, None) == pytest.approx(9 * side + 2 * 3, rel=2e-3)


def test_result_has_no_minimum_by_default():
    assert RouteResult(proposals=[]).min_distance_km is None


# -- côte choisie --------------------------------------------------------------------


def climb(bottom: LatLon, top: LatLon, length_m: float = 900) -> ClimbRef:
    return ClimbRef(bottom=bottom, top=top, length_m=length_m)


def test_request_without_climb_is_still_valid():
    req = RouteRequest(kind="loop", start=P, distance_km=10)
    assert req.climb is None
    assert RouteResult(proposals=[]).too_far is False


def test_climb_counts_as_a_point():
    points = [east(0.1 * i) for i in range(1, 11)]
    ref = climb(east(1), east(1, 0.5))
    req = RouteRequest(kind="loop", start=P, distance_km=10, via=points[:9], climb=ref)
    assert req.climb == ref
    with pytest.raises(ValidationError, match="10 points de passage au plus, côte comprise"):
        RouteRequest(kind="loop", start=P, distance_km=10, via=points, climb=ref)


@pytest.mark.parametrize("length", [0, -5, 20_001])
def test_climb_length_bounds(length):
    with pytest.raises(ValidationError):
        climb(east(1), east(2), length)


def test_crow_tour_goes_up_the_climb():
    ref = climb(east(3), east(3, 4))
    assert crow_tour_km(P, [], None, ref) == pytest.approx(3 + 4 + 5, rel=1e-3)
    assert crow_tour_km(P, [], east(0, 4), ref) == pytest.approx(3 + 4 + 3, rel=1e-3)


def test_crow_tour_does_not_count_a_point_on_the_climb_twice():
    ref = climb(east(3), east(3, 4))
    assert crow_tour_km(P, [east(3, 2)], None, ref) == pytest.approx(12, rel=1e-3)


def test_a_to_b_with_a_climb_counts_the_detour():
    with pytest.raises(ValidationError, match="Le trajet est trop long"):
        RouteRequest(kind="a_to_b", start=P, end=east(5), climb=climb(east(25), east(26)))


def test_climbs_radius_bounds():
    assert ClimbsRequest(center=P).radius_km == 5
    for radius in (2, 10):
        assert ClimbsRequest(center=P, radius_km=radius).radius_km == radius
    for radius in (1.9, 10.1):
        with pytest.raises(ValidationError):
            ClimbsRequest(center=P, radius_km=radius)
