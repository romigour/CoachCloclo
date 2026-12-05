"""Couche des chemins : les tronçons du graphe tels que le générateur les voit.

Sert à la carte du parcours (comprendre pourquoi une boucle passe par tel endroit)
et, plus tard, au tracé manuel. La classe est celle de l'arête après construction
du graphe, reclassements des trottoirs compris.
"""

from pydantic import BaseModel

from coach.parcours.graph import Graph
from coach.parcours.osm import CostClass
from coach.parcours.trace import simplify_line


class PathSection(BaseModel):
    geometry: list[tuple[float, float]]  # (lat, lon) simplifiés, arrondis à ~1 m
    cls: CostClass
    forest_share: float
    linked: bool  # dans la partie du graphe reliée au départ (sens ignorés)
    name: str | None = None
    oneway: bool = False
    no_waypoint: bool = False


class WaysLayer(BaseModel):
    sections: list[PathSection]


def ways_layer(full: Graph, linked: Graph | None) -> WaysLayer:
    """Un tronçon par arête de `full` ; `linked` est la composante du départ, ou None
    si l'accroche a échoué (tous les tronçons sont alors marqués reliés)."""
    linked_ids = None if linked is None else linked.edge_ids()
    sections = []
    for eid in sorted(full.edge_ids()):
        e = full.edge(eid)
        line = simplify_line([(lat, lon) for lat, lon, _ in e.points])
        sections.append(
            PathSection(
                geometry=[(round(lat, 5), round(lon, 5)) for lat, lon in line],
                cls=e.cls,
                forest_share=round(e.forest_share, 2),
                linked=linked_ids is None or eid in linked_ids,
                name=e.name,
                oneway=e.oneway,
                no_waypoint=e.no_waypoint,
            )
        )
    return WaysLayer(sections=sections)
