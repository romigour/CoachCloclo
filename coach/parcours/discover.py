"""Côtes autour d'un centre, prêtes à afficher (conception du 2026-12-15, 6.3)."""

from collections.abc import Callable

from coach.analysis.gpx import ProfilePoint
from coach.parcours.climbs import Climb, climb_name, detect_climbs
from coach.parcours.geo import haversine_m
from coach.parcours.graph import Graph, Point3, component_lengths
from coach.parcours.models import DISTANCE_MIN_KM, ClimbView, LatLon
from coach.parcours.trace import points_of, simplify_line

SHOWN_MIN_M = 150.0  # plus courte, sa pente est trop peu sûre
LINKED_MIN_M = DISTANCE_MIN_KM * 1000  # aucune boucle ne tient dans un réseau plus petit


def climbs_around(
    graph: Graph,
    center: LatLon,
    radius_km: float,
    cancelled: Callable[[], bool] = lambda: False,
) -> list[ClimbView]:
    """Côtes dont le bas est à `radius_km` au plus du centre, les plus proches d'abord.

    Lève JobCancelled si `cancelled()` devient vrai.
    """
    climbs = [c for c in detect_climbs(graph, cancelled) if c.length_m >= SHOWN_MIN_M]
    label, length = component_lengths(graph)
    near = sorted(
        ((haversine_m((center.lat, center.lon), graph.nodes[c.bottom]), c) for c in climbs
         if length[label[c.bottom]] >= LINKED_MIN_M),
        key=lambda x: x[0],
    )
    return [
        _view(graph, c, f"c{k}", far / 1000)
        for k, (far, c) in enumerate(near, 1)
        if far <= radius_km * 1000
    ]


def _view(graph: Graph, c: Climb, id: str, distance_km: float) -> ClimbView:
    points = points_of(graph, list(c.steps))
    bottom, top = (
        LatLon(lat=graph.nodes[n][0], lon=graph.nodes[n][1]) for n in (c.bottom, c.top)
    )
    return ClimbView(
        id=id,
        name=climb_name(graph, c.steps),
        length_m=round(c.length_m),
        up_m=round(c.up_m),
        grade=round(c.grade, 3),
        car_free_share=round(c.car_free_share, 2),
        forest_share=round(c.forest_share, 2),
        distance_km=round(distance_km, 2),
        bottom=bottom,
        top=top,
        geometry=simplify_line([(lat, lon) for lat, lon, _ in points]),
        profile=_profile(points),
    )


def _profile(points: list[Point3]) -> list[ProfilePoint]:
    out, km = [], 0.0
    for before, (lat, lon, ele) in zip([points[0], *points], points):
        km += haversine_m(before[:2], (lat, lon)) / 1000
        out.append(ProfilePoint(km=round(km, 3), ele_m=round(ele, 1)))
    return out
